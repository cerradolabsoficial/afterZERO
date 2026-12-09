"""Linear RAW photometry, facial skin tone measurement, and EXIF extraction for batch editing."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from backend.exif_extractor import (
    _format_exposure_time,
    _parse_exif_timestamp,
)
from backend.models import ExifMetadata, FaceMetrics

try:
    import rawpy

    RAWPY_AVAILABLE = True
except ImportError:  # pragma: no cover
    rawpy = None  # type: ignore[assignment]
    RAWPY_AVAILABLE = False


class EditExifInfo(BaseModel):
    base: ExifMetadata = Field(default_factory=ExifMetadata)
    flash_fired: bool = False
    flash_raw: Optional[str] = None
    white_balance_mode: Optional[str] = None
    color_temperature: Optional[int] = None
    exposure_compensation: Optional[float] = None


class PhotometryFeatures(BaseModel):
    source: str = "preview_fallback"  # "raw_linear" | "preview_fallback"
    y_p05: float = 0.01
    y_p25: float = 0.06
    y_p50: float = 0.18
    y_p75: float = 0.36
    y_p95: float = 0.72
    y_p98: float = 0.85
    highlight_clip_ratio: float = 0.0
    shadow_crush_ratio: float = 0.0
    dynamic_range_stops: float = 4.0

    has_face: bool = False
    face_count: int = 0
    skin_y: Optional[float] = None
    skin_rg: Optional[float] = None
    skin_bg: Optional[float] = None
    skin_gm: Optional[float] = None

    scene_rg: float = 1.0
    scene_bg: float = 1.0
    scene_gm: float = 1.0
    backlight_stops: float = 0.0
    lab_hist: list[float] = Field(default_factory=list)
    flash_fired: bool = False


def _parse_flash_fired(flash_val: object) -> bool:
    if flash_val is None:
        return False
    try:
        # In EXIF (-n numeric), bit 0 indicates flash fired
        code = int(float(flash_val))
        return (code & 1) == 1
    except (TypeError, ValueError):
        text = str(flash_val).lower()
        if "did not fire" in text or "no flash" in text or "off" in text:
            return False
        return "fired" in text or "flash" in text


def extract_edit_exif_batch(
    raw_files: list[Path], exiftool_bin: str
) -> dict[Path, EditExifInfo]:
    """Read EXIF tags needed for context clustering and photometry in batches."""
    result: dict[Path, EditExifInfo] = {}
    chunk_size = 200
    tags = [
        "-DateTimeOriginal",
        "-SubSecDateTimeOriginal",
        "-CreateDate",
        "-FileModifyDate",
        "-Orientation",
        "-Model",
        "-LensModel",
        "-FNumber",
        "-ExposureTime",
        "-ISO",
        "-FocalLength",
        "-Flash",
        "-WhiteBalance",
        "-ColorTemperature",
        "-ExposureCompensation",
    ]

    for i in range(0, len(raw_files), chunk_size):
        chunk = raw_files[i : i + chunk_size]
        cmd = [exiftool_bin, "-j", "-n", "-q", "-q", *tags, *[str(p) for p in chunk]]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if not proc.stdout.strip():
            continue
        try:
            records = json.loads(proc.stdout)
        except json.JSONDecodeError:
            records = []

        for rec in records:
            src = rec.get("SourceFile")
            if not src:
                continue
            src_path = Path(src).resolve()
            ts, ts_iso = _parse_exif_timestamp(rec, src_path)

            def _to_int(val: object, default: Optional[int] = None) -> Optional[int]:
                try:
                    return int(round(float(val))) if val is not None else default  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    return default

            def _to_float(val: object, digits: int = 1) -> Optional[float]:
                try:
                    return round(float(val), digits) if val is not None else None  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    return None

            base = ExifMetadata(
                timestamp=ts,
                timestamp_iso=ts_iso,
                camera_model=str(rec["Model"]) if rec.get("Model") else None,
                lens_model=str(rec["LensModel"]) if rec.get("LensModel") else None,
                f_number=_to_float(rec.get("FNumber"), 1),
                exposure_time=_format_exposure_time(rec.get("ExposureTime")),
                iso=_to_int(rec.get("ISO")),
                focal_length=_to_float(rec.get("FocalLength"), 1),
                orientation=_to_int(rec.get("Orientation"), 1) or 1,
            )

            flash_raw = rec.get("Flash")
            result[src_path] = EditExifInfo(
                base=base,
                flash_fired=_parse_flash_fired(flash_raw),
                flash_raw=str(flash_raw) if flash_raw is not None else None,
                white_balance_mode=str(rec["WhiteBalance"]) if rec.get("WhiteBalance") is not None else None,
                color_temperature=_to_int(rec.get("ColorTemperature")),
                exposure_compensation=_to_float(rec.get("ExposureCompensation"), 2),
            )

    for p in raw_files:
        rp = p.resolve()
        if rp not in result:
            ts, ts_iso = _parse_exif_timestamp({}, rp)
            result[rp] = EditExifInfo(base=ExifMetadata(timestamp=ts, timestamp_iso=ts_iso))

    return result


def _resize_max_dim_float(img: np.ndarray, max_dim: int) -> np.ndarray:
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest <= max_dim:
        return img
    scale = max_dim / float(longest)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)


def extract_raw_linear_small(
    raw_path: Path, max_dim: int = 640
) -> tuple[Optional[np.ndarray], str]:
    """
    Decode RAW file into a compact float32 linear RGB array in [0, 1] using rawpy
    with fixed daylight WB and half_size=True for low RAM usage on M2 8GB.
    """
    if not RAWPY_AVAILABLE or rawpy is None:
        return None, "preview_fallback"

    try:
        with rawpy.imread(str(raw_path)) as raw:
            daylight_wb = getattr(raw, "daylight_whitebalance", None)
            wb_kwargs: dict = {}
            if (
                daylight_wb is not None
                and len(daylight_wb) >= 3
                and all(np.isfinite(v) and v > 0 for v in daylight_wb[:3])
            ):
                g_val = float(daylight_wb[1]) or 1.0
                wb_4 = [float(v) / g_val for v in daylight_wb[:4]]
                if len(wb_4) == 3:
                    wb_4.append(wb_4[1])
                wb_kwargs["user_wb"] = wb_4
            else:
                wb_kwargs["use_camera_wb"] = False

            rgb16 = raw.postprocess(
                half_size=True,
                no_auto_bright=True,
                gamma=(1, 1),
                output_bps=16,
                output_color=rawpy.ColorSpace.sRGB,
                **wb_kwargs,
            )

        rgb_lin = rgb16.astype(np.float32) / 65535.0
        del rgb16
        rgb_small = _resize_max_dim_float(rgb_lin, max_dim)
        return np.clip(rgb_small, 0.0, 1.0), "raw_linear"
    except Exception:
        return None, "preview_fallback"


def fallback_linear_from_preview(
    preview_path: Optional[Path], max_dim: int = 640
) -> Optional[np.ndarray]:
    """Convert an sRGB preview JPEG to approximate linear RGB [0, 1] for fallback photometry."""
    if preview_path is None or not preview_path.exists():
        return None
    try:
        with Image.open(preview_path) as img:
            if img.mode != "RGB":
                img = img.convert("RGB")
            arr = np.asarray(img, dtype=np.float32) / 255.0
        small = _resize_max_dim_float(arr, max_dim)
        # Approximate inverse sRGB gamma
        return np.clip(np.power(np.clip(small, 0.0, 1.0), 2.2), 0.0, 1.0)
    except Exception:
        return None


def _compute_lab_histogram(rgb_lin: np.ndarray) -> list[float]:
    """Compute a compact 24-bin normalized CIE Lab histogram (8 L + 8 a + 8 b)."""
    srgb = np.power(np.clip(rgb_lin, 0.0, 1.0), 1.0 / 2.2)
    u8 = np.clip(srgb * 255.0, 0, 255).astype(np.uint8)
    lab = cv2.cvtColor(u8, cv2.COLOR_RGB2LAB)
    hist_parts: list[np.ndarray] = []
    for ch in range(3):
        h = cv2.calcHist([lab], [ch], None, [8], [0, 256]).flatten().astype(np.float64)
        total = h.sum()
        if total > 0:
            h /= total
        hist_parts.append(h)
    combined = np.concatenate(hist_parts)
    norm = combined.sum()
    if norm > 0:
        combined /= norm
    return [round(float(x), 5) for x in combined]


def compute_photometry_features(
    raw_path: Path,
    preview_path: Optional[Path] = None,
    faces: Optional[list[FaceMetrics]] = None,
    flash_fired: bool = False,
) -> PhotometryFeatures:
    """
    Compute linear luminance percentiles, highlight/shadow clipping, scene illuminant ratios,
    facial skin region luminance/chromaticity, backlight index, and CIE Lab histogram.
    """
    rgb_lin, source = extract_raw_linear_small(raw_path, max_dim=640)
    if rgb_lin is None:
        rgb_lin = fallback_linear_from_preview(preview_path, max_dim=640)
        source = "preview_fallback"

    if rgb_lin is None or rgb_lin.size == 0:
        return PhotometryFeatures(source=source, flash_fired=flash_fired)

    h, w = rgb_lin.shape[:2]
    r = rgb_lin[:, :, 0]
    g = rgb_lin[:, :, 1]
    b = rgb_lin[:, :, 2]

    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    p05, p25, p50, p75, p95, p98 = [
        float(v) for v in np.percentile(lum, [5, 25, 50, 75, 95, 98])
    ]

    highlight_clip = float(np.mean(np.max(rgb_lin, axis=2) > 0.92))
    shadow_crush = float(np.mean(lum < 0.015))
    dr_stops = math.log2(max(p98, 1e-4) / max(p05, 1e-4))

    # Neutral midtones for overall illuminant ratios
    mid_mask = (lum > 0.03) & (lum < 0.78) & (g > 1e-4)
    if np.count_nonzero(mid_mask) < 50:
        mid_mask = g > 1e-4

    if np.any(mid_mask):
        r_m = r[mid_mask]
        g_m = g[mid_mask]
        b_m = b[mid_mask]
        scene_rg = float(np.median(r_m / np.maximum(g_m, 1e-4)))
        scene_bg = float(np.median(b_m / np.maximum(g_m, 1e-4)))
        scene_gm = float(np.median(g_m / np.maximum(0.5 * (r_m + b_m), 1e-4)))
    else:
        scene_rg, scene_bg, scene_gm = 1.0, 1.0, 1.0

    # Facial skin region photometry (central cheek/forehead region of top-2 largest faces)
    faces_list = faces or []
    top_faces = sorted(faces_list, key=lambda f: f.area, reverse=True)[:2]
    skin_y: Optional[float] = None
    skin_rg: Optional[float] = None
    skin_bg: Optional[float] = None
    skin_gm: Optional[float] = None
    backlight_stops = 0.0

    if top_faces:
        face_mask = np.zeros((h, w), dtype=bool)
        bg_exclude = np.zeros((h, w), dtype=bool)

        for f in top_faces:
            x1, y1, x2, y2 = f.bbox
            fw = max(1e-4, x2 - x1)
            fh = max(1e-4, y2 - y1)

            # Full face exclusion for background estimation
            bx1 = max(0, min(w - 1, int(x1 * w)))
            by1 = max(0, min(h - 1, int(y1 * h)))
            bx2 = max(bx1 + 1, min(w, int(x2 * w)))
            by2 = max(by1 + 1, min(h, int(y2 * h)))
            bg_exclude[by1:by2, bx1:bx2] = True

            # Inner skin box (cheeks/forehead, avoiding hair & edges)
            sx1 = max(0, min(w - 1, int((x1 + 0.25 * fw) * w)))
            sy1 = max(0, min(h - 1, int((y1 + 0.25 * fh) * h)))
            sx2 = max(sx1 + 1, min(w, int((x1 + 0.75 * fw) * w)))
            sy2 = max(sy1 + 1, min(h, int((y1 + 0.70 * fh) * h)))
            face_mask[sy1:sy2, sx1:sx2] = True

        valid_skin = face_mask & (lum > 0.004) & (lum < 0.92) & (g > 1e-4)
        if np.count_nonzero(valid_skin) < 16:
            valid_skin = face_mask & (g > 1e-4)

        if np.any(valid_skin):
            r_s = r[valid_skin]
            g_s = g[valid_skin]
            b_s = b[valid_skin]
            y_s = lum[valid_skin]

            skin_y = round(float(np.median(y_s)), 5)
            skin_rg = round(float(np.median(r_s / np.maximum(g_s, 1e-4))), 5)
            skin_bg = round(float(np.median(b_s / np.maximum(g_s, 1e-4))), 5)
            skin_gm = round(float(np.median(g_s / np.maximum(0.5 * (r_s + b_s), 1e-4))), 5)

            bg_pixels = lum[~bg_exclude] if np.any(~bg_exclude) else lum
            bg_p90 = float(np.percentile(bg_pixels, 90))
            raw_bl = math.log2(max(bg_p90, 1e-4) / max(skin_y, 1e-4))
            backlight_stops = round(max(-4.0, min(6.0, raw_bl)), 3)

    lab_hist = _compute_lab_histogram(rgb_lin)

    return PhotometryFeatures(
        source=source,
        y_p05=round(p05, 5),
        y_p25=round(p25, 5),
        y_p50=round(p50, 5),
        y_p75=round(p75, 5),
        y_p95=round(p95, 5),
        y_p98=round(p98, 5),
        highlight_clip_ratio=round(highlight_clip, 5),
        shadow_crush_ratio=round(shadow_crush, 5),
        dynamic_range_stops=round(dr_stops, 3),
        has_face=len(top_faces) > 0 and skin_y is not None,
        face_count=len(faces_list),
        skin_y=skin_y,
        skin_rg=skin_rg,
        skin_bg=skin_bg,
        skin_gm=skin_gm,
        scene_rg=round(scene_rg, 5),
        scene_bg=round(scene_bg, 5),
        scene_gm=round(scene_gm, 5),
        backlight_stops=backlight_stops,
        lab_hist=lab_hist,
        flash_fired=flash_fired,
    )
