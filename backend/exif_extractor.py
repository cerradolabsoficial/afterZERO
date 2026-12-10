"""Fast Canon RAW (.CR2/.CR3) metadata and PreviewImage extraction via ExifTool."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageOps

from backend.config import (
    CACHE_DIR_NAME,
    DEFAULT_THUMB_MAX_SIZE,
    SUPPORTED_RAW_EXTENSIONS,
    find_exiftool,
)
from backend.models import ExifMetadata


class ExifToolError(RuntimeError):
    """Raised when ExifTool is unavailable or fails critically."""


def discover_canon_raws(root_dir: Path) -> list[Path]:
    """Find all top-level .CR2 and .CR3 files (case-insensitive) in root_dir."""
    if not root_dir.exists() or not root_dir.is_dir():
        raise FileNotFoundError(f"Pasta não encontrada: {root_dir}")

    raws: list[Path] = []
    for entry in root_dir.iterdir():
        if entry.is_file() and not entry.name.startswith("."):
            if entry.suffix.lower() in SUPPORTED_RAW_EXTENSIONS:
                raws.append(entry)

    raws.sort(key=lambda p: p.name.lower())
    return raws


def find_matching_xmps(raw_path: Path, dir_entries_lower: dict[str, Path]) -> list[Path]:
    """Find sidecar .xmp files matching a RAW file (e.g., IMG_001.xmp or IMG_001.CR3.xmp)."""
    candidates = [
        f"{raw_path.stem}.xmp".lower(),
        f"{raw_path.name}.xmp".lower(),
    ]
    matches: list[Path] = []
    seen: set[Path] = set()
    for key in candidates:
        found = dir_entries_lower.get(key)
        if found and found not in seen and found.is_file():
            matches.append(found)
            seen.add(found)
    return matches


def _parse_exif_timestamp(record: dict, raw_path: Path) -> tuple[Optional[float], Optional[str]]:
    """Parse EXIF SubSecDateTimeOriginal / DateTimeOriginal / CreateDate into epoch + ISO."""
    raw_val = (
        record.get("SubSecDateTimeOriginal")
        or record.get("DateTimeOriginal")
        or record.get("CreateDate")
        or record.get("FileModifyDate")
    )
    if isinstance(raw_val, str) and raw_val.strip():
        text = raw_val.strip()
        # Strip timezone suffix like -03:00 or +00:00 or Z if present for uniform parsing
        tz_part = ""
        if len(text) > 19:
            for sep in ("+", "-", "Z"):
                idx = text.find(sep, 19)
                if idx != -1:
                    tz_part = text[idx:]
                    text = text[:idx]
                    break

        formats = [
            "%Y:%m:%d %H:%M:%S.%f",
            "%Y:%m:%d %H:%M:%S",
            "%Y-%m-%d %H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S",
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(text, fmt)
                return dt.timestamp(), dt.isoformat() + tz_part
            except ValueError:
                continue

    # Fallback to file modification time
    try:
        mtime = raw_path.stat().st_mtime
        return mtime, datetime.fromtimestamp(mtime).isoformat()
    except OSError:
        return None, None


def _format_exposure_time(val: object) -> Optional[str]:
    if val is None:
        return None
    try:
        sec = float(val)
        if sec <= 0:
            return None
        if sec >= 1.0:
            return f"{sec:.1f}s" if sec % 1 else f"{int(sec)}s"
        denom = round(1.0 / sec)
        return f"1/{denom}s"
    except (TypeError, ValueError):
        return str(val)


def extract_exif_batch(
    raw_files: list[Path],
    exiftool_bin: str,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> dict[Path, ExifMetadata]:
    """Read EXIF timestamps and shooting metadata in fast batched ExifTool calls."""
    result: dict[Path, ExifMetadata] = {}
    chunk_size = 50
    total = len(raw_files)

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
    ]

    for i in range(0, len(raw_files), chunk_size):
        chunk = raw_files[i : i + chunk_size]
        cmd = [exiftool_bin, "-j", "-n", "-q", "-q", *tags, *[str(p) for p in chunk]]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.stdout.strip():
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
                orient = rec.get("Orientation", 1)
                try:
                    orient_int = int(orient)
                except (TypeError, ValueError):
                    orient_int = 1

                fnum = rec.get("FNumber")
                try:
                    fnum_val = round(float(fnum), 1) if fnum is not None else None
                except (TypeError, ValueError):
                    fnum_val = None

                iso = rec.get("ISO")
                try:
                    iso_val = int(round(float(iso))) if iso is not None else None
                except (TypeError, ValueError):
                    iso_val = None

                fl = rec.get("FocalLength")
                try:
                    fl_val = round(float(fl), 1) if fl is not None else None
                except (TypeError, ValueError):
                    fl_val = None

                result[src_path] = ExifMetadata(
                    timestamp=ts,
                    timestamp_iso=ts_iso,
                    camera_model=str(rec["Model"]) if rec.get("Model") else None,
                    lens_model=str(rec["LensModel"]) if rec.get("LensModel") else None,
                    f_number=fnum_val,
                    exposure_time=_format_exposure_time(rec.get("ExposureTime")),
                    iso=iso_val,
                    focal_length=fl_val,
                    orientation=orient_int,
                )

        if progress_cb and total > 0:
            done_exif = min(i + len(chunk), total)
            progress_cb(
                done_exif,
                total,
                f"Lendo metadados EXIF ({done_exif}/{total})...",
            )

    # Ensure every file has at least fallback metadata
    for p in raw_files:
        rp = p.resolve()
        if rp not in result:
            ts, ts_iso = _parse_exif_timestamp({}, rp)
            result[rp] = ExifMetadata(timestamp=ts, timestamp_iso=ts_iso)

    return result


def make_photo_id(filename: str) -> str:
    """Stable short unique ID derived from filename."""
    return hashlib.sha1(filename.encode("utf-8")).hexdigest()[:12]


def _apply_orientation(img: Image.Image, raw_orientation: int) -> Image.Image:
    """Apply embedded JPEG EXIF orientation first, then fall back to RAW EXIF orientation."""
    exif = img.getexif()
    jpeg_orient = exif.get(274) if exif else None  # 274 = Orientation
    if jpeg_orient and jpeg_orient != 1:
        return ImageOps.exif_transpose(img)

    # Canon PreviewImage sometimes omits EXIF orientation tag even when RAW is rotated
    if raw_orientation == 3:
        return img.rotate(180, expand=True)
    if raw_orientation == 6:
        return img.rotate(-90, expand=True)
    if raw_orientation == 8:
        return img.rotate(90, expand=True)
    if raw_orientation == 2:
        return img.transpose(Image.FLIP_LEFT_RIGHT)
    if raw_orientation == 4:
        return img.transpose(Image.FLIP_TOP_BOTTOM)
    if raw_orientation == 5:
        return img.transpose(Image.TRANSPOSE)
    if raw_orientation == 7:
        return img.transpose(Image.TRANSVERSE)
    return img


def _extract_single_fallback(
    raw_path: Path, target_preview: Path, exiftool_bin: str
) -> bool:
    """Fallback extraction if batch -PreviewImage yielded empty output for a specific RAW."""
    for tag in ("-PreviewImage", "-JpgFromRaw", "-ThumbnailImage"):
        cmd = [exiftool_bin, "-b", tag, str(raw_path)]
        proc = subprocess.run(cmd, capture_output=True, check=False)
        if proc.returncode == 0 and len(proc.stdout) > 1024 and proc.stdout[:2] == b"\xff\xd8":
            target_preview.write_bytes(proc.stdout)
            return True
    return False


def _finalize_preview_and_thumb(
    raw_path: Path,
    preview_path: Path,
    thumb_path: Path,
    raw_orientation: int,
    exiftool_bin: str,
) -> tuple[bool, int, int, Optional[str]]:
    """Verify extracted preview (or fallback), normalize orientation, and generate thumbnail."""
    try:
        if not preview_path.exists() or preview_path.stat().st_size < 1024:
            ok = _extract_single_fallback(raw_path, preview_path, exiftool_bin)
            if not ok:
                return False, 0, 0, "Não foi possível extrair PreviewImage deste RAW"

        with Image.open(preview_path) as img:
            img.load()
            exif = img.getexif()
            jpeg_orient = exif.get(274) if exif else None
            needs_rotate = (jpeg_orient is not None and jpeg_orient != 1) or (
                (jpeg_orient is None or jpeg_orient == 1) and raw_orientation != 1
            )

            oriented = _apply_orientation(img, raw_orientation) if needs_rotate else img
            if oriented.mode != "RGB":
                oriented = oriented.convert("RGB")

            width, height = oriented.size

            # Save upright preview if rotated so MediaPipe and browser match 1:1
            if needs_rotate:
                oriented.save(preview_path, format="JPEG", quality=92, optimize=False)

            # Create fast-loading thumbnail for the review grid
            thumb = oriented.copy()
            thumb.thumbnail((DEFAULT_THUMB_MAX_SIZE, DEFAULT_THUMB_MAX_SIZE), Image.Resampling.LANCZOS)
            thumb.save(thumb_path, format="JPEG", quality=82, optimize=False)

        return True, width, height, None
    except Exception as exc:
        return False, 0, 0, f"Erro ao processar preview: {exc}"


def extract_previews_to_cache(
    root_dir: Path,
    raw_files: list[Path],
    exif_map: dict[Path, ExifMetadata],
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> dict[Path, dict]:
    """
    Extract embedded JPEGs from Canon RAWs using `exiftool -b -PreviewImage`
    into `<root_dir>/.culling_cache/previews` and create thumbnails in
    `<root_dir>/.culling_cache/thumbs`.
    """
    exiftool_bin = find_exiftool()
    if not exiftool_bin:
        raise ExifToolError(
            "ExifTool não encontrado. Instale via Homebrew: `brew install exiftool`."
        )

    cache_dir = root_dir / CACHE_DIR_NAME
    previews_dir = cache_dir / "previews"
    thumbs_dir = cache_dir / "thumbs"
    previews_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    total = len(raw_files)
    if total == 0:
        return {}

    # Step 1: Fast parallelized extraction in small chunks using `exiftool -b -PreviewImage -w! ...`
    # Output filename pattern: `<stem>__<ext>.jpg` prevents collision between IMG_001.CR2 and IMG_001.CR3
    chunk_size = 12
    chunks = [raw_files[start : start + chunk_size] for start in range(0, total, chunk_size)]
    out_pattern = str(previews_dir / "%f__%e.jpg")

    def _run_extract_chunk(chunk: list[Path]) -> int:
        cmd = [
            exiftool_bin,
            "-b",
            "-PreviewImage",
            "-w!",
            out_pattern,
            "-q",
            "-q",
            *[str(p) for p in chunk],
        ]
        subprocess.run(cmd, capture_output=True, check=False)
        return len(chunk)

    done_extract = 0
    with ThreadPoolExecutor(max_workers=2) as extract_pool:
        extract_futures = [extract_pool.submit(_run_extract_chunk, ch) for ch in chunks]
        for fut in as_completed(extract_futures):
            done_extract += fut.result()
            if progress_cb:
                progress_cb(
                    done_extract,
                    total * 2,
                    f"Extraindo previews via ExifTool ({done_extract}/{total})...",
                )

    # Step 2: Normalize EXIF orientation, apply fallback if needed, and build thumbnails in parallel
    results: dict[Path, dict] = {}
    max_workers = min(8, max(2, (os.cpu_count() or 4)))

    def _task(raw_path: Path) -> tuple[Path, dict]:
        ext_clean = raw_path.suffix.lstrip(".")
        preview_name = f"{raw_path.stem}__{ext_clean}.jpg"
        preview_path = previews_dir / preview_name
        thumb_path = thumbs_dir / preview_name
        raw_orient = exif_map.get(raw_path.resolve(), ExifMetadata()).orientation

        ok, w, h, err = _finalize_preview_and_thumb(
            raw_path, preview_path, thumb_path, raw_orient, exiftool_bin
        )
        return raw_path, {
            "ok": ok,
            "preview_path": preview_path if ok else None,
            "thumb_path": thumb_path if ok else None,
            "preview_relpath": f"previews/{preview_name}" if ok else None,
            "thumb_relpath": f"thumbs/{preview_name}" if ok else None,
            "width": w,
            "height": h,
            "error": err,
        }

    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_task, p) for p in raw_files]
        for fut in as_completed(futures):
            raw_path, info = fut.result()
            results[raw_path] = info
            completed += 1
            if progress_cb:
                progress_cb(
                    total + completed,
                    total * 2,
                    f"Preparando miniaturas e orientação ({completed}/{total})...",
                )

    return results
