"""Few-shot adaptive batch editing engine, context matching, burst smoothing, and safe undo."""

from __future__ import annotations

import math
import json
import shutil
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import quote

from pydantic import BaseModel, Field

from backend.analyzer import PhotoAnalyzer
from backend.config import (
    DEFAULT_EDIT_BURST_SECONDS,
    DEFAULT_ORPHAN_DISTANCE_THRESHOLD,
    EDIT_BACKUP_DIR_NAME,
    EDIT_STRENGTH_MULTIPLIERS,
    EDIT_UNDO_LOG_FILENAME,
    SUPPORTED_EDIT_RAW_EXTENSIONS,
    find_exiftool,
)
from backend.exif_extractor import (
    ExifToolError,
    extract_previews_to_cache,
    find_matching_xmps,
    make_photo_id,
)
from backend.models import ExifMetadata, FaceMetrics, JobProgress
from backend.photometry import (
    EditExifInfo,
    PhotometryFeatures,
    compute_photometry_features,
    extract_edit_exif_batch,
)
from backend.xmp_engine import build_adapted_xmp, is_edited_xmp, read_xmp_sliders


class BatchEditError(RuntimeError):
    """Raised when batch edit scanning, planning, applying, or undoing fails."""


class EditScanRequest(BaseModel):
    root_dir: str = Field(..., description="Caminho absoluto da pasta ou drive com arquivos RAW")


class EditOptions(BaseModel):
    adapt_exposure: bool = True
    adapt_wb: bool = True
    adapt_tone: bool = True
    smooth_bursts: bool = True
    prioritize_faces: bool = True
    overwrite_existing_xmp: bool = False
    copy_local_masks: bool = False
    copy_crop: bool = False
    strength: Literal["soft", "balanced", "strong"] = "balanced"
    anchor_enabled: dict[str, bool] = Field(default_factory=dict)
    anchor_labels: dict[str, str] = Field(default_factory=dict)
    manual_overrides: dict[str, str] = Field(default_factory=dict)


class AnchorInfo(BaseModel):
    photo_id: str
    filename: str
    raw_path: str
    xmp_path: str
    thumb_url: Optional[str] = None
    preview_url: Optional[str] = None
    label: str
    enabled: bool = True
    sliders: dict[str, Any] = Field(default_factory=dict)
    metrics_summary: dict[str, Any] = Field(default_factory=dict)
    exif: ExifMetadata = Field(default_factory=ExifMetadata)
    flash_fired: bool = False
    assigned_count: int = 0


class PhotoEditPlan(BaseModel):
    photo_id: str
    filename: str
    thumb_url: Optional[str] = None
    preview_url: Optional[str] = None
    is_anchor: bool = False
    has_existing_xmp: bool = False
    existing_xmp_name: Optional[str] = None
    selected: bool = True
    assigned_anchor_id: Optional[str] = None
    assigned_anchor_label: Optional[str] = None
    match_distance: float = 0.0
    confidence: float = 100.0
    is_orphan: bool = False
    warning_reason: Optional[str] = None
    predicted_sliders: dict[str, float | int] = Field(default_factory=dict)
    deltas: dict[str, float | int] = Field(default_factory=dict)
    burst_id: Optional[int] = None
    exif: ExifMetadata = Field(default_factory=ExifMetadata)
    flash_fired: bool = False
    has_face: bool = False
    photometry_source: str = "preview_fallback"


class EditPreviewRequest(BaseModel):
    options: EditOptions = Field(default_factory=EditOptions)


class EditApplyRequest(BaseModel):
    root_dir: str
    photo_ids: Optional[list[str]] = None
    options: EditOptions = Field(default_factory=EditOptions)


class EditUndoRequest(BaseModel):
    root_dir: str


class _ScannedEditPhoto:
    """Internal per-photo state retained in memory for instant plan recalculation."""

    def __init__(
        self,
        *,
        photo_id: str,
        raw_path: Path,
        xmp_path: Optional[Path],
        is_anchor: bool,
        anchor_sliders: dict[str, Any],
        thumb_url: Optional[str],
        preview_url: Optional[str],
        edit_exif: EditExifInfo,
        features: PhotometryFeatures,
    ) -> None:
        self.photo_id = photo_id
        self.raw_path = raw_path
        self.xmp_path = xmp_path
        self.is_anchor = is_anchor
        self.anchor_sliders = anchor_sliders
        self.thumb_url = thumb_url
        self.preview_url = preview_url
        self.edit_exif = edit_exif
        self.features = features


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def discover_edit_raws(root_dir: Path) -> list[Path]:
    """Find all top-level RAW/DNG files supported by the batch editor."""
    if not root_dir.exists() or not root_dir.is_dir():
        raise FileNotFoundError(f"Pasta não encontrada: {root_dir}")

    raws: list[Path] = []
    for entry in root_dir.iterdir():
        if entry.is_file() and not entry.name.startswith("."):
            if entry.suffix.lower() in SUPPORTED_EDIT_RAW_EXTENSIONS:
                raws.append(entry)

    raws.sort(key=lambda p: p.name.lower())
    return raws


def get_edit_undo_log_path(root_dir: Path) -> Path:
    return root_dir / EDIT_UNDO_LOG_FILENAME


def read_edit_undo_log(root_dir: Path) -> Optional[dict]:
    path = get_edit_undo_log_path(root_dir)
    if not path.exists() or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def compute_context_distance(
    photo_feat: PhotometryFeatures,
    photo_ts: Optional[float],
    anchor_feat: PhotometryFeatures,
    anchor_ts: Optional[float],
) -> tuple[float, Optional[str]]:
    """
    Compute context distance between a target photo and an anchor photo.
    Lower = closer lighting & color context. Returns (distance, warning_reason).
    """
    dist = 0.0
    reasons: list[str] = []

    if photo_feat.flash_fired != anchor_feat.flash_fired:
        dist += 0.45
        reasons.append("Uso de flash diferente da âncora")

    # Compact Lab histogram L1 distance normalized to [0, 1]
    if photo_feat.lab_hist and anchor_feat.lab_hist and len(photo_feat.lab_hist) == len(anchor_feat.lab_hist):
        l1 = sum(abs(a - b) for a, b in zip(photo_feat.lab_hist, anchor_feat.lab_hist))
        lab_dist = min(1.0, 0.5 * l1)
        dist += 0.35 * lab_dist
        if lab_dist > 0.55:
            reasons.append("Paleta/iluminação diferente")

    # Illuminant chromaticity difference
    rg_diff = abs(math.log(max(photo_feat.scene_rg, 1e-4) / max(anchor_feat.scene_rg, 1e-4)))
    bg_diff = abs(math.log(max(photo_feat.scene_bg, 1e-4) / max(anchor_feat.scene_bg, 1e-4)))
    chroma_dist = min(1.0, (rg_diff + bg_diff) / 0.8)
    dist += 0.25 * chroma_dist
    if chroma_dist > 0.60 and "Paleta/iluminação diferente" not in reasons:
        reasons.append("Temperatura de luz muito diferente")

    # Luminance + dynamic range difference
    ev_gap = abs(
        math.log2(max(photo_feat.y_p50, 1e-4) / max(anchor_feat.y_p50, 1e-4))
    )
    dr_gap = abs(photo_feat.dynamic_range_stops - anchor_feat.dynamic_range_stops)
    lum_dist = min(1.0, ev_gap / 3.0 + dr_gap / 6.0)
    dist += 0.20 * lum_dist

    # Temporal proximity bonus (same sequence / block of event)
    if photo_ts is not None and anchor_ts is not None:
        dt_minutes = abs(photo_ts - anchor_ts) / 60.0
        if dt_minutes <= 10.0:
            dist -= 0.12 * (1.0 - dt_minutes / 10.0)
        elif dt_minutes > 90.0:
            dist += 0.06

    dist = round(max(0.0, dist), 4)
    reason = "; ".join(reasons) if reasons else (
        "Iluminação distante das âncoras editadas" if dist > DEFAULT_ORPHAN_DISTANCE_THRESHOLD else None
    )
    return dist, reason


def compute_adapted_sliders(
    photo_feat: PhotometryFeatures,
    anchor_feat: PhotometryFeatures,
    anchor_sliders: dict[str, Any],
    options: EditOptions,
) -> tuple[dict[str, float | int], dict[str, float | int]]:
    """
    Compute per-photo Lightroom dynamic sliders relative to an anchor photo
    by normalizing raw linear photometry, skin tone, and dynamic range.
    """
    mult = EDIT_STRENGTH_MULTIPLIERS.get(options.strength, 1.0)

    base_exp = float(anchor_sliders.get("exposure", 0.0))
    base_temp = int(anchor_sliders.get("temperature", 5500))
    base_tint = int(anchor_sliders.get("tint", 0))
    base_contrast = int(anchor_sliders.get("contrast", 0))
    base_high = int(anchor_sliders.get("highlights", 0))
    base_shad = int(anchor_sliders.get("shadows", 0))
    base_whites = int(anchor_sliders.get("whites", 0))
    base_blacks = int(anchor_sliders.get("blacks", 0))

    use_faces = (
        options.prioritize_faces
        and photo_feat.has_face
        and anchor_feat.has_face
        and photo_feat.skin_y is not None
        and anchor_feat.skin_y is not None
    )

    # 1. Exposure2012
    if options.adapt_exposure:
        if use_faces and photo_feat.skin_y and anchor_feat.skin_y:
            y_a = 0.70 * anchor_feat.skin_y + 0.30 * max(anchor_feat.y_p50, 1e-4)
            y_b = 0.70 * photo_feat.skin_y + 0.30 * max(photo_feat.y_p50, 1e-4)
        else:
            y_a = max(anchor_feat.y_p50, 1e-4)
            y_b = max(photo_feat.y_p50, 1e-4)

        ev_delta = _clamp(math.log2(y_a / y_b), -2.5, 2.5) * mult
        # Highlight protection if target photo already has clipped highlights
        if ev_delta > 0 and photo_feat.highlight_clip_ratio > 0.08:
            attenuation = _clamp(1.0 - (photo_feat.highlight_clip_ratio - 0.08) * 3.0, 0.35, 1.0)
            ev_delta *= attenuation

        new_exp = round(_clamp(base_exp + ev_delta, -3.5, 3.5), 2)
    else:
        new_exp = round(base_exp, 2)

    # 2. White Balance (Temperature in Mireds + Tint)
    if options.adapt_wb:
        safe_base_temp = _clamp(float(base_temp), 2500.0, 12000.0)
        mired_a = 1_000_000.0 / safe_base_temp

        if (
            use_faces
            and photo_feat.skin_rg
            and photo_feat.skin_bg
            and photo_feat.skin_gm
            and anchor_feat.skin_rg
            and anchor_feat.skin_bg
            and anchor_feat.skin_gm
        ):
            rg_a = 0.65 * anchor_feat.skin_rg + 0.35 * anchor_feat.scene_rg
            bg_a = 0.65 * anchor_feat.skin_bg + 0.35 * anchor_feat.scene_bg
            gm_a = 0.65 * anchor_feat.skin_gm + 0.35 * anchor_feat.scene_gm

            rg_b = 0.65 * photo_feat.skin_rg + 0.35 * photo_feat.scene_rg
            bg_b = 0.65 * photo_feat.skin_bg + 0.35 * photo_feat.scene_bg
            gm_b = 0.65 * photo_feat.skin_gm + 0.35 * photo_feat.scene_gm
        else:
            rg_a, bg_a, gm_a = anchor_feat.scene_rg, anchor_feat.scene_bg, anchor_feat.scene_gm
            rg_b, bg_b, gm_b = photo_feat.scene_rg, photo_feat.scene_bg, photo_feat.scene_gm

        br_a = max(bg_a / max(rg_a, 1e-4), 1e-4)
        br_b = max(bg_b / max(rg_b, 1e-4), 1e-4)
        ratio_br = br_b / br_a
        # Higher B/R in target photo means cooler/bluer light -> warm up (lower Mireds, higher Kelvin)
        delta_mireds = _clamp(-75.0 * math.log(max(ratio_br, 1e-4)) * mult, -110.0, 110.0)
        mired_new = _clamp(mired_a + delta_mireds, 100.0, 400.0)
        new_temp = int(_clamp(round((1_000_000.0 / mired_new) / 50.0) * 50, 2500, 12000))

        gm_ratio = max(gm_b / max(gm_a, 1e-4), 1e-4)
        # Higher G/M ratio means greener cast -> add magenta (+Tint)
        delta_tint = _clamp(45.0 * math.log(gm_ratio) * mult, -25.0, 25.0)
        new_tint = int(round(_clamp(base_tint + delta_tint, -60, 60)))
    else:
        new_temp = int(base_temp)
        new_tint = int(base_tint)

    # 3. Dynamic Range & Tone (Highlights, Shadows, Whites, Blacks, Contrast)
    if options.adapt_tone:
        backlight_delta = photo_feat.backlight_stops - anchor_feat.backlight_stops
        dr_delta = photo_feat.dynamic_range_stops - anchor_feat.dynamic_range_stops
        clip_delta = photo_feat.highlight_clip_ratio - anchor_feat.highlight_clip_ratio
        crush_delta = photo_feat.shadow_crush_ratio - anchor_feat.shadow_crush_ratio

        delta_high = int(
            round(
                _clamp(
                    (-18.0 * clip_delta * 10.0 - 10.0 * max(0.0, backlight_delta) - 6.0 * dr_delta)
                    * mult,
                    -35,
                    35,
                )
            )
        )
        delta_shad = int(
            round(
                _clamp(
                    (14.0 * backlight_delta + 18.0 * crush_delta * 10.0 + 6.0 * dr_delta) * mult,
                    -35,
                    35,
                )
            )
        )
        delta_whites = int(round(_clamp((-8.0 * clip_delta * 10.0) * mult, -20, 20)))
        delta_blacks = int(round(_clamp((8.0 * crush_delta * 10.0) * mult, -20, 20)))
        delta_contrast = int(round(_clamp((-4.0 * dr_delta) * mult, -15, 15)))

        new_high = int(_clamp(base_high + delta_high, -100, 100))
        new_shad = int(_clamp(base_shad + delta_shad, -100, 100))
        new_whites = int(_clamp(base_whites + delta_whites, -100, 100))
        new_blacks = int(_clamp(base_blacks + delta_blacks, -100, 100))
        new_contrast = int(_clamp(base_contrast + delta_contrast, -100, 100))
    else:
        new_high = int(base_high)
        new_shad = int(base_shad)
        new_whites = int(base_whites)
        new_blacks = int(base_blacks)
        new_contrast = int(base_contrast)

    predicted = {
        "Exposure2012": new_exp,
        "Temperature": new_temp,
        "Tint": new_tint,
        "Contrast2012": new_contrast,
        "Highlights2012": new_high,
        "Shadows2012": new_shad,
        "Whites2012": new_whites,
        "Blacks2012": new_blacks,
    }
    deltas = {
        "exposure": round(new_exp - base_exp, 2),
        "temperature": int(new_temp - base_temp),
        "tint": int(new_tint - base_tint),
        "contrast": int(new_contrast - base_contrast),
        "highlights": int(new_high - base_high),
        "shadows": int(new_shad - base_shad),
        "whites": int(new_whites - base_whites),
        "blacks": int(new_blacks - base_blacks),
    }
    return predicted, deltas


def apply_burst_smoothing(
    plans: list[PhotoEditPlan],
    scanned_by_id: dict[str, _ScannedEditPhoto],
    burst_seconds: float = DEFAULT_EDIT_BURST_SECONDS,
) -> list[PhotoEditPlan]:
    """
    Smooth consecutive burst photos sharing the same anchor and flash state
    so adjacent frames don't flicker in exposure or white balance.
    """
    candidates = [
        p
        for p in plans
        if not p.is_anchor
        and p.assigned_anchor_id is not None
        and p.exif.timestamp is not None
    ]
    candidates.sort(key=lambda p: (p.exif.timestamp or 0.0, p.filename.lower()))

    bursts: list[list[PhotoEditPlan]] = []
    for item in candidates:
        if not bursts:
            bursts.append([item])
            continue
        prev = bursts[-1][-1]
        dt = abs((item.exif.timestamp or 0.0) - (prev.exif.timestamp or 0.0))
        if (
            dt <= burst_seconds
            and item.assigned_anchor_id == prev.assigned_anchor_id
            and item.flash_fired == prev.flash_fired
        ):
            bursts[-1].append(item)
        else:
            bursts.append([item])

    for b_idx, burst in enumerate(bursts, start=1):
        for p in burst:
            p.burst_id = b_idx
        if len(burst) < 2:
            continue

        med_exp = statistics.median(float(p.predicted_sliders["Exposure2012"]) for p in burst)
        med_temp = statistics.median(float(p.predicted_sliders["Temperature"]) for p in burst)
        med_tint = statistics.median(float(p.predicted_sliders["Tint"]) for p in burst)
        med_high = statistics.median(float(p.predicted_sliders["Highlights2012"]) for p in burst)
        med_shad = statistics.median(float(p.predicted_sliders["Shadows2012"]) for p in burst)

        for p in burst:
            anchor_scan = scanned_by_id.get(p.assigned_anchor_id or "")
            base_s = anchor_scan.anchor_sliders if anchor_scan else {}

            p.predicted_sliders["Exposure2012"] = round(
                0.55 * float(p.predicted_sliders["Exposure2012"]) + 0.45 * med_exp, 2
            )
            smoothed_temp = 0.55 * float(p.predicted_sliders["Temperature"]) + 0.45 * med_temp
            p.predicted_sliders["Temperature"] = int(round(smoothed_temp / 50.0) * 50)
            p.predicted_sliders["Tint"] = int(
                round(0.55 * float(p.predicted_sliders["Tint"]) + 0.45 * med_tint)
            )
            p.predicted_sliders["Highlights2012"] = int(
                round(0.55 * float(p.predicted_sliders["Highlights2012"]) + 0.45 * med_high)
            )
            p.predicted_sliders["Shadows2012"] = int(
                round(0.55 * float(p.predicted_sliders["Shadows2012"]) + 0.45 * med_shad)
            )

            p.deltas["exposure"] = round(
                float(p.predicted_sliders["Exposure2012"]) - float(base_s.get("exposure", 0.0)), 2
            )
            p.deltas["temperature"] = int(
                int(p.predicted_sliders["Temperature"]) - int(base_s.get("temperature", 5500))
            )
            p.deltas["tint"] = int(int(p.predicted_sliders["Tint"]) - int(base_s.get("tint", 0)))
            p.deltas["highlights"] = int(
                int(p.predicted_sliders["Highlights2012"]) - int(base_s.get("highlights", 0))
            )
            p.deltas["shadows"] = int(
                int(p.predicted_sliders["Shadows2012"]) - int(base_s.get("shadows", 0))
            )

    return plans


def build_edit_plan(
    scanned_photos: list[_ScannedEditPhoto],
    options: EditOptions,
) -> tuple[list[AnchorInfo], list[PhotoEditPlan], list[dict]]:
    """
    Build anchors list, per-photo edit plans, and context summaries from scanned photos and options.
    """
    scanned_by_id = {p.photo_id: p for p in scanned_photos}
    anchors_raw = [p for p in scanned_photos if p.is_anchor and p.xmp_path is not None]

    anchor_infos: list[AnchorInfo] = []
    enabled_anchors: list[_ScannedEditPhoto] = []
    labels_by_id: dict[str, str] = {}

    for idx, a in enumerate(anchors_raw, start=1):
        enabled = options.anchor_enabled.get(a.photo_id, True)
        default_label = f"Âncora {idx}"
        if a.features.flash_fired:
            default_label = f"Âncora {idx} (Flash)"
        label = (options.anchor_labels.get(a.photo_id) or "").strip() or default_label
        labels_by_id[a.photo_id] = label

        if enabled:
            enabled_anchors.append(a)

        anchor_infos.append(
            AnchorInfo(
                photo_id=a.photo_id,
                filename=a.raw_path.name,
                raw_path=str(a.raw_path),
                xmp_path=str(a.xmp_path),
                thumb_url=a.thumb_url,
                preview_url=a.preview_url,
                label=label,
                enabled=enabled,
                sliders=a.anchor_sliders,
                metrics_summary={
                    "y_p50": round(a.features.y_p50, 4),
                    "skin_y": a.features.skin_y,
                    "backlight_stops": a.features.backlight_stops,
                    "has_face": a.features.has_face,
                    "source": a.features.source,
                },
                exif=a.edit_exif.base,
                flash_fired=a.features.flash_fired,
                assigned_count=0,
            )
        )

    plans: list[PhotoEditPlan] = []
    anchor_counts: dict[str, int] = {a.photo_id: 0 for a in anchors_raw}

    for p in scanned_photos:
        if p.is_anchor:
            plans.append(
                PhotoEditPlan(
                    photo_id=p.photo_id,
                    filename=p.raw_path.name,
                    thumb_url=p.thumb_url,
                    preview_url=p.preview_url,
                    is_anchor=True,
                    has_existing_xmp=True,
                    existing_xmp_name=p.xmp_path.name if p.xmp_path else None,
                    selected=False,
                    assigned_anchor_id=p.photo_id,
                    assigned_anchor_label=labels_by_id.get(p.photo_id, p.raw_path.name),
                    match_distance=0.0,
                    confidence=100.0,
                    is_orphan=False,
                    predicted_sliders={},
                    deltas={},
                    exif=p.edit_exif.base,
                    flash_fired=p.features.flash_fired,
                    has_face=p.features.has_face,
                    photometry_source=p.features.source,
                )
            )
            continue

        if not enabled_anchors:
            plans.append(
                PhotoEditPlan(
                    photo_id=p.photo_id,
                    filename=p.raw_path.name,
                    thumb_url=p.thumb_url,
                    preview_url=p.preview_url,
                    is_anchor=False,
                    has_existing_xmp=p.xmp_path is not None,
                    existing_xmp_name=p.xmp_path.name if p.xmp_path else None,
                    selected=False,
                    is_orphan=True,
                    warning_reason="Nenhuma âncora ativa",
                    exif=p.edit_exif.base,
                    flash_fired=p.features.flash_fired,
                    has_face=p.features.has_face,
                    photometry_source=p.features.source,
                )
            )
            continue

        manual_anchor_id = options.manual_overrides.get(p.photo_id)
        chosen_anchor: Optional[_ScannedEditPhoto] = None
        chosen_dist = 0.0
        warning_reason: Optional[str] = None

        if manual_anchor_id and manual_anchor_id in scanned_by_id and scanned_by_id[manual_anchor_id].is_anchor:
            chosen_anchor = scanned_by_id[manual_anchor_id]
            chosen_dist, warning_reason = compute_context_distance(
                p.features,
                p.edit_exif.base.timestamp,
                chosen_anchor.features,
                chosen_anchor.edit_exif.base.timestamp,
            )
        else:
            best_pair: Optional[tuple[float, Optional[str], _ScannedEditPhoto]] = None
            for anc in enabled_anchors:
                d, reason = compute_context_distance(
                    p.features,
                    p.edit_exif.base.timestamp,
                    anc.features,
                    anc.edit_exif.base.timestamp,
                )
                if best_pair is None or d < best_pair[0]:
                    best_pair = (d, reason, anc)
            assert best_pair is not None
            chosen_dist, warning_reason, chosen_anchor = best_pair

        confidence = round(max(0.0, min(100.0, (1.0 - chosen_dist / 1.1) * 100.0)), 1)
        is_orphan = chosen_dist > DEFAULT_ORPHAN_DISTANCE_THRESHOLD
        if not is_orphan:
            warning_reason = None

        predicted, deltas = compute_adapted_sliders(
            p.features,
            chosen_anchor.features,
            chosen_anchor.anchor_sliders,
            options,
        )

        has_existing = p.xmp_path is not None
        should_select = (not has_existing) or options.overwrite_existing_xmp
        anchor_counts[chosen_anchor.photo_id] = anchor_counts.get(chosen_anchor.photo_id, 0) + 1

        plans.append(
            PhotoEditPlan(
                photo_id=p.photo_id,
                filename=p.raw_path.name,
                thumb_url=p.thumb_url,
                preview_url=p.preview_url,
                is_anchor=False,
                has_existing_xmp=has_existing,
                existing_xmp_name=p.xmp_path.name if p.xmp_path else None,
                selected=should_select,
                assigned_anchor_id=chosen_anchor.photo_id,
                assigned_anchor_label=labels_by_id.get(chosen_anchor.photo_id, chosen_anchor.raw_path.name),
                match_distance=chosen_dist,
                confidence=confidence,
                is_orphan=is_orphan,
                warning_reason=warning_reason,
                predicted_sliders=predicted,
                deltas=deltas,
                exif=p.edit_exif.base,
                flash_fired=p.features.flash_fired,
                has_face=p.features.has_face,
                photometry_source=p.features.source,
            )
        )

    if options.smooth_bursts and enabled_anchors:
        apply_burst_smoothing(plans, scanned_by_id)

    for info in anchor_infos:
        info.assigned_count = anchor_counts.get(info.photo_id, 0)

    # Build context summaries grouped by assigned anchor
    context_summaries: list[dict] = []
    for info in anchor_infos:
        if not info.enabled:
            continue
        group_targets = [
            pl for pl in plans if not pl.is_anchor and pl.assigned_anchor_id == info.photo_id
        ]
        orphan_count = sum(1 for pl in group_targets if pl.is_orphan)
        avg_conf = (
            round(sum(pl.confidence for pl in group_targets) / len(group_targets), 1)
            if group_targets
            else 100.0
        )
        context_summaries.append(
            {
                "anchor_id": info.photo_id,
                "anchor_filename": info.filename,
                "label": info.label,
                "thumb_url": info.thumb_url,
                "target_count": len(group_targets),
                "orphan_count": orphan_count,
                "avg_confidence": avg_conf,
                "flash_fired": info.flash_fired,
            }
        )

    return anchor_infos, plans, context_summaries


def apply_batch_edits(
    root_dir: Path,
    scanned_photos: list[_ScannedEditPhoto],
    plans: list[PhotoEditPlan],
    options: EditOptions,
    photo_ids: Optional[list[str]] = None,
) -> dict:
    """
    Write adapted .xmp sidecars for selected target photos while preserving anchors intact
    and recording backups + edit_undo_log.json for 1-click full rollback.
    """
    root_dir = root_dir.resolve()
    if not root_dir.exists() or not root_dir.is_dir():
        raise BatchEditError(f"Pasta não encontrada: {root_dir}")

    scanned_by_id = {p.photo_id: p for p in scanned_photos}
    plan_by_id = {p.photo_id: p for p in plans}

    if photo_ids is not None:
        target_ids = list(dict.fromkeys(photo_ids))
    else:
        target_ids = [p.photo_id for p in plans if p.selected and not p.is_anchor]

    if not target_ids:
        raise BatchEditError("Nenhuma foto selecionada para aplicar edição.")

    timestamp_slug = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = root_dir / EDIT_BACKUP_DIR_NAME / timestamp_slug

    created_files: list[str] = []
    overwritten_records: list[dict[str, str]] = []
    skipped: list[str] = []

    for pid in target_ids:
        plan = plan_by_id.get(pid)
        target_scan = scanned_by_id.get(pid)
        if not plan or not target_scan:
            continue

        if target_scan.is_anchor:
            skipped.append(target_scan.raw_path.name)
            continue

        if target_scan.xmp_path is not None and not options.overwrite_existing_xmp:
            skipped.append(target_scan.raw_path.name)
            continue

        anchor_scan = scanned_by_id.get(plan.assigned_anchor_id or "")
        if not anchor_scan or not anchor_scan.xmp_path or not anchor_scan.xmp_path.exists():
            skipped.append(target_scan.raw_path.name)
            continue

        xml_out = build_adapted_xmp(
            anchor_xmp_path=anchor_scan.xmp_path,
            target_raw_filename=target_scan.raw_path.name,
            slider_overrides=plan.predicted_sliders,
            copy_local_masks=options.copy_local_masks,
            copy_crop=options.copy_crop,
        )

        # Target XMP path: overwrite existing sidecar path if present, else standard <stem>.xmp
        out_xmp_path = target_scan.xmp_path or (target_scan.raw_path.with_suffix(".xmp"))

        if out_xmp_path.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup_file = backup_dir / out_xmp_path.name
            shutil.copy2(str(out_xmp_path), str(backup_file))
            overwritten_records.append(
                {
                    "xmp_path": str(out_xmp_path),
                    "backup_path": str(backup_file),
                }
            )
        else:
            created_files.append(str(out_xmp_path))

        out_xmp_path.write_text(xml_out, encoding="utf-8")

    total_written = len(created_files) + len(overwritten_records)
    if total_written == 0:
        raise BatchEditError(
            "Nenhum arquivo .xmp foi gravado (verifique se as fotos selecionadas já possuem .xmp ou se há âncoras válidas)."
        )

    undo_payload = {
        "version": 1,
        "timestamp": datetime.now().astimezone().isoformat(),
        "root_dir": str(root_dir),
        "backup_dir": str(backup_dir) if overwritten_records else None,
        "created_files": created_files,
        "overwritten_files": overwritten_records,
        "total_created": len(created_files),
        "total_overwritten": len(overwritten_records),
        "skipped": skipped,
    }
    undo_log_path = get_edit_undo_log_path(root_dir)
    undo_log_path.write_text(
        json.dumps(undo_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return {
        "ok": True,
        "root_dir": str(root_dir),
        "total_created": len(created_files),
        "total_overwritten": len(overwritten_records),
        "total_written": total_written,
        "skipped_count": len(skipped),
        "undo_log_path": str(undo_log_path),
    }


def undo_last_batch_edit(root_dir: Path) -> dict:
    """
    Revert the last batch edit recorded in `<root_dir>/edit_undo_log.json`:
    delete newly created .xmp files and restore backed-up .xmp files.
    """
    root_dir = root_dir.resolve()
    undo_log_path = get_edit_undo_log_path(root_dir)
    log_data = read_edit_undo_log(root_dir)
    if not log_data:
        raise BatchEditError("Nenhum registro edit_undo_log.json encontrado nesta pasta.")

    deleted_count = 0
    restored_count = 0

    for path_str in log_data.get("created_files", []):
        p = Path(path_str)
        if p.exists() and p.is_file():
            p.unlink()
            deleted_count += 1

    for rec in log_data.get("overwritten_files", []):
        dst = Path(rec["xmp_path"])
        bak = Path(rec["backup_path"])
        if bak.exists() and bak.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(bak), str(dst))
            bak.unlink()
            restored_count += 1

    backup_dir_str = log_data.get("backup_dir")
    if backup_dir_str:
        bdir = Path(backup_dir_str)
        if bdir.exists() and bdir.is_dir():
            try:
                if not any(bdir.iterdir()):
                    bdir.rmdir()
            except OSError:
                pass

    backup_root = root_dir / EDIT_BACKUP_DIR_NAME
    if backup_root.exists() and backup_root.is_dir():
        try:
            if not any(backup_root.iterdir()):
                backup_root.rmdir()
        except OSError:
            pass

    if undo_log_path.exists():
        undo_log_path.unlink()

    return {
        "ok": True,
        "deleted_count": deleted_count,
        "restored_count": restored_count,
    }


class EditSession:
    """Thread-safe controller for scanning folders, computing adaptive plans, and writing XMPs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.root_dir: Optional[Path] = None
        self.scanned_photos: list[_ScannedEditPhoto] = []
        self.options: EditOptions = EditOptions()
        self.anchors: list[AnchorInfo] = []
        self.plans: list[PhotoEditPlan] = []
        self.contexts: list[dict] = []
        self.progress: JobProgress = JobProgress()
        self.apply_completed: bool = False
        self.last_apply_result: Optional[dict] = None
        self._worker: Optional[threading.Thread] = None
        self._scan_token: int = 0
        self._start_time: Optional[float] = None

    def _update_progress(
        self,
        *,
        status: Optional[str] = None,
        phase: Optional[str] = None,
        current: Optional[int] = None,
        total: Optional[int] = None,
        percent: Optional[float] = None,
        message: Optional[str] = None,
        error: Optional[str] = None,
        start_time: Optional[float] = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self.progress.status = status  # type: ignore[assignment]
            if phase is not None:
                self.progress.phase = phase
            if current is not None:
                self.progress.current = current
            if total is not None:
                self.progress.total = total
            if percent is not None:
                self.progress.percent = round(min(100.0, max(0.0, percent)), 1)
            if message is not None:
                self.progress.message = message
            if error is not None:
                self.progress.error = error
            if start_time is not None:
                self.progress.elapsed_seconds = round(time.time() - start_time, 1)

    def start_scan(self, req: EditScanRequest) -> JobProgress:
        root = Path(req.root_dir).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Pasta não encontrada: {root}")
        if not find_exiftool():
            raise ExifToolError(
                "ExifTool não encontrado no sistema. Instale via Homebrew: `brew install exiftool`."
            )

        with self._lock:
            if self.progress.status == "running":
                raise RuntimeError("Já existe um escaneamento de edição em andamento.")
            self._scan_token += 1
            token = self._scan_token
            self.root_dir = root
            self.scanned_photos = []
            self.anchors = []
            self.plans = []
            self.contexts = []
            self.options = EditOptions()
            self.apply_completed = False
            self.last_apply_result = None
            self.progress = JobProgress(
                status="running",
                phase="discover",
                current=0,
                total=0,
                percent=0.0,
                message="Localizando RAWs e arquivos .xmp editados na pasta...",
                error=None,
                elapsed_seconds=0.0,
            )

        self._worker = threading.Thread(
            target=self._run_scan_pipeline,
            args=(root, token),
            daemon=True,
        )
        self._worker.start()
        return self.get_progress()

    def run_scan_sync(self, req: EditScanRequest) -> dict:
        """Synchronous scan execution for automated tests."""
        root = Path(req.root_dir).expanduser().resolve()
        with self._lock:
            self._scan_token += 1
            token = self._scan_token
            self.root_dir = root
            self.scanned_photos = []
            self.anchors = []
            self.plans = []
            self.contexts = []
            self.options = EditOptions()
            self.apply_completed = False
            self.last_apply_result = None
            self.progress = JobProgress(status="running", phase="discover")

        self._run_scan_pipeline(root, token)
        if self.progress.status == "error":
            raise RuntimeError(self.progress.error or "Erro desconhecido no escaneamento de edição")
        return self.get_session_payload()

    def _run_scan_pipeline(self, root: Path, token: int) -> None:
        start_time = time.time()
        with self._lock:
            self._start_time = start_time
        try:
            exiftool_bin = find_exiftool()
            if not exiftool_bin:
                raise ExifToolError("ExifTool não encontrado.")

            raw_files = discover_edit_raws(root)
            total = len(raw_files)
            if total == 0:
                self._update_progress(
                    status="completed",
                    phase="done",
                    current=0,
                    total=0,
                    percent=100.0,
                    message="Nenhum arquivo RAW (.CR2, .CR3, .DNG, .ARW, .NEF, etc.) encontrado nesta pasta.",
                    start_time=start_time,
                )
                return

            dir_entries_lower = {
                e.name.lower(): e for e in root.iterdir() if e.is_file()
            }

            # 1. EXIF batch (including Flash)
            self._update_progress(
                phase="exif",
                current=0,
                total=total,
                percent=5.0,
                message=f"Lendo EXIF e flash de {total} fotos...",
                start_time=start_time,
            )
            edit_exif_map = extract_edit_exif_batch(raw_files, exiftool_bin)
            base_exif_map = {k: v.base for k, v in edit_exif_map.items()}

            # 2. Extract previews/thumbs for fast UI display + face detection
            def _on_extract(cur: int, tot: int, msg: str) -> None:
                pct = 10.0 + (30.0 * (cur / max(tot, 1)))
                self._update_progress(
                    phase="extract",
                    current=min(cur, total),
                    total=total,
                    percent=pct,
                    message=msg,
                    start_time=start_time,
                )

            preview_map = extract_previews_to_cache(
                root, raw_files, base_exif_map, progress_cb=_on_extract
            )

            # 3. Face detection on previews (sequential MediaPipe) + bounded linear RAW photometry
            self._update_progress(
                phase="photometry",
                current=0,
                total=total,
                percent=42.0,
                message="Analisando fotometria RAW linear, rostos e contexto de luz...",
                start_time=start_time,
            )

            faces_by_path: dict[Path, list[FaceMetrics]] = {}
            with PhotoAnalyzer(max_faces=4) as analyzer:
                for idx, raw_path in enumerate(raw_files, start=1):
                    pinfo = preview_map.get(raw_path, {})
                    preview_path: Optional[Path] = pinfo.get("preview_path")
                    if pinfo.get("ok") and preview_path:
                        analysis = analyzer.analyze_image(preview_path)
                        faces_by_path[raw_path] = analysis["faces"]
                    else:
                        faces_by_path[raw_path] = []
                    if idx % 5 == 0 or idx == total:
                        self._update_progress(
                            phase="photometry",
                            current=idx,
                            total=total,
                            percent=42.0 + (22.0 * (idx / total)),
                            message=f"Detectando rostos/pele ({idx}/{total})...",
                            start_time=start_time,
                        )

            def _analyze_photometry(raw_path: Path) -> tuple[Path, PhotometryFeatures]:
                rp = raw_path.resolve()
                pinfo = preview_map.get(raw_path, {})
                preview_path: Optional[Path] = pinfo.get("preview_path")
                e_info = edit_exif_map.get(rp, EditExifInfo())
                feats = compute_photometry_features(
                    raw_path=raw_path,
                    preview_path=preview_path,
                    faces=faces_by_path.get(raw_path, []),
                    flash_fired=e_info.flash_fired,
                )
                return raw_path, feats

            features_map: dict[Path, PhotometryFeatures] = {}
            # Bounded workers=2 keeps RAM comfortably below 1-1.5GB on M2 8GB
            with ThreadPoolExecutor(max_workers=2) as pool:
                for idx, (raw_path, feats) in enumerate(
                    pool.map(_analyze_photometry, raw_files), start=1
                ):
                    features_map[raw_path] = feats
                    self._update_progress(
                        phase="photometry",
                        current=idx,
                        total=total,
                        percent=64.0 + (30.0 * (idx / total)),
                        message=f"Medindo luz e cor no RAW ({idx}/{total}): {raw_path.name}",
                        start_time=start_time,
                    )

            # 4. Assemble scanned photo records and detect edited .xmp anchors
            scanned: list[_ScannedEditPhoto] = []
            for raw_path in raw_files:
                rp = raw_path.resolve()
                pinfo = preview_map.get(raw_path, {})
                xmps = find_matching_xmps(raw_path, dir_entries_lower)
                xmp_path = xmps[0] if xmps else None
                is_anchor = bool(xmp_path and is_edited_xmp(xmp_path))
                anchor_sliders = read_xmp_sliders(xmp_path) if is_anchor and xmp_path else {}

                pid = make_photo_id(raw_path.name)
                preview_path = pinfo.get("preview_path")
                thumb_path = pinfo.get("thumb_path")

                scanned.append(
                    _ScannedEditPhoto(
                        photo_id=pid,
                        raw_path=rp,
                        xmp_path=xmp_path,
                        is_anchor=is_anchor,
                        anchor_sliders=anchor_sliders,
                        thumb_url=(
                            f"/api/edit/image/thumbs/{quote(thumb_path.name)}?t={token}"
                            if pinfo.get("ok") and thumb_path
                            else None
                        ),
                        preview_url=(
                            f"/api/edit/image/previews/{quote(preview_path.name)}?t={token}"
                            if pinfo.get("ok") and preview_path
                            else None
                        ),
                        edit_exif=edit_exif_map.get(rp, EditExifInfo()),
                        features=features_map.get(raw_path, PhotometryFeatures()),
                    )
                )

            anchors, plans, contexts = build_edit_plan(scanned, self.options)

            with self._lock:
                self.scanned_photos = scanned
                self.anchors = anchors
                self.plans = plans
                self.contexts = contexts

            anchor_count = len(anchors)
            target_count = sum(1 for p in plans if not p.is_anchor)
            self._update_progress(
                status="completed",
                phase="done",
                current=total,
                total=total,
                percent=100.0,
                message=(
                    f"Pronto! {anchor_count} âncora(s) detectada(s) e {target_count} foto(s) analisada(s)."
                ),
                start_time=start_time,
            )
        except Exception as exc:
            self._update_progress(
                status="error",
                phase="error",
                message=f"Erro no escaneamento: {exc}",
                error=str(exc),
                start_time=start_time,
            )

    def recalculate_plan(self, options: EditOptions) -> dict:
        with self._lock:
            self.options = options
            anchors, plans, contexts = build_edit_plan(self.scanned_photos, options)
            self.anchors = anchors
            self.plans = plans
            self.contexts = contexts
            return self.get_session_payload()

    def get_progress(self) -> JobProgress:
        with self._lock:
            copy = self.progress.model_copy()
            if copy.status == "running" and self._start_time is not None:
                copy.elapsed_seconds = round(time.time() - self._start_time, 1)
            return copy

    def get_session_payload(self) -> dict:
        with self._lock:
            undo_data = read_edit_undo_log(self.root_dir) if self.root_dir else None
            undo_summary = None
            if undo_data:
                undo_summary = {
                    "timestamp": undo_data.get("timestamp"),
                    "total_created": undo_data.get("total_created", 0),
                    "total_overwritten": undo_data.get("total_overwritten", 0),
                }

            total_photos = len(self.plans)
            anchor_count = len(self.anchors)
            target_count = sum(1 for p in self.plans if not p.is_anchor)
            selected_count = sum(1 for p in self.plans if not p.is_anchor and p.selected)
            orphan_count = sum(1 for p in self.plans if not p.is_anchor and p.is_orphan)
            existing_xmp_count = sum(
                1 for p in self.plans if not p.is_anchor and p.has_existing_xmp
            )

            return {
                "root_dir": str(self.root_dir) if self.root_dir else None,
                "progress": self.progress.model_dump(),
                "options": self.options.model_dump(),
                "counts": {
                    "total": total_photos,
                    "anchors": anchor_count,
                    "targets": target_count,
                    "selected": selected_count,
                    "orphans": orphan_count,
                    "existing_xmp": existing_xmp_count,
                },
                "anchors": [a.model_dump() for a in self.anchors],
                "contexts": self.contexts,
                "plans": [p.model_dump() for p in self.plans],
                "has_undo_log": undo_data is not None,
                "undo_summary": undo_summary,
                "apply_completed": self.apply_completed,
                "last_apply_result": self.last_apply_result,
            }

    def apply(self, req: EditApplyRequest) -> dict:
        with self._lock:
            root = Path(req.root_dir).expanduser().resolve()
            self.options = req.options
            anchors, plans, contexts = build_edit_plan(self.scanned_photos, req.options)
            self.anchors = anchors
            self.plans = plans
            self.contexts = contexts

            result = apply_batch_edits(
                root_dir=root,
                scanned_photos=self.scanned_photos,
                plans=self.plans,
                options=req.options,
                photo_ids=req.photo_ids,
            )
            self.apply_completed = True
            self.last_apply_result = result
            return result

    def mark_undo_completed(self) -> None:
        with self._lock:
            self.apply_completed = False
            self.last_apply_result = None
