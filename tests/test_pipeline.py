"""End-to-end and unit tests for afterZERO Canon RAW culling pipeline."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.analyzer import compute_ear, compute_laplacian_variance
from backend.config import CACHE_DIR_NAME, HIGHLIGHTS_DIR_NAME, UNDO_LOG_FILENAME, find_exiftool
from backend.file_ops import move_highlights, undo_last_move
from backend.grouper import group_and_preselect
from backend.models import ExifMetadata, PhotoItem, ScanRequest
from backend.server import app, session


def _make_patterned_jpeg(path: Path, seed: int, blur_ksize: int = 0) -> None:
    """Create a synthetic textured image (sharp or blurred) saved as JPEG."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", (900, 600), color=(35 + (seed * 25) % 120, 45, 55))
    draw = ImageDraw.Draw(img)

    # Distinct visual structure per seed so different seeds have distinct perceptual hashes
    if seed % 2 == 0:
        for x in range(60, 840, 40):
            draw.rectangle([x, 80, x + 20, 520], fill=(220, 220, 220))
        draw.ellipse([320, 180, 580, 420], fill=(180, 90, 60), outline=(255, 255, 255), width=6)
    else:
        for y in range(60, 540, 35):
            draw.line([(40, y), (860, y)], fill=(235, 200, 90), width=8)
        draw.polygon([(120, 500), (450, 80), (780, 500)], fill=(60, 160, 210), outline=(255, 255, 255))

    # Add fine high-frequency detail in center for sharpness measurement
    arr = np.asarray(img).copy()
    noise = rng.integers(-35, 36, size=(240, 360, 3), dtype=np.int16)
    region = arr[180:420, 270:630].astype(np.int16) + noise
    arr[180:420, 270:630] = np.clip(region, 0, 255).astype(np.uint8)

    if blur_ksize > 0:
        arr = cv2.GaussianBlur(arr, (blur_ksize, blur_ksize), 0)

    Image.fromarray(arr).save(path, format="JPEG", quality=92)


def _create_canon_raw_fixture(
    raw_path: Path,
    preview_jpg: Path,
    exif_datetime: str,
    exiftool_bin: str,
) -> None:
    """
    Create a TIFF-backed .CR2 fixture containing a real embedded PreviewImage tag
    readable by `exiftool -b -PreviewImage` and real EXIF DateTimeOriginal.
    """
    # Base TIFF container (Canon CR2 is TIFF-based and ExifTool writes PreviewImage into it)
    base_tiff = Image.new("RGB", (64, 48), color=(20, 20, 20))
    base_tiff.save(raw_path, format="TIFF")

    cmd = [
        exiftool_bin,
        "-overwrite_original",
        f"-PreviewImage<={preview_jpg}",
        f"-DateTimeOriginal={exif_datetime}",
        "-Model=Canon EOS R5",
        "-FNumber=2.8",
        "-ExposureTime=1/250",
        "-ISO=400",
        "-FocalLength=85",
        str(raw_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ExifTool fixture creation failed: {proc.stderr}"


def test_ear_formula_open_vs_closed():
    open_eye = [(0.0, 0.0), (10.0, 6.0), (20.0, 6.0), (30.0, 0.0), (20.0, -6.0), (10.0, -6.0)]
    closed_eye = [(0.0, 0.0), (10.0, 1.0), (20.0, 1.0), (30.0, 0.0), (20.0, -1.0), (10.0, -1.0)]

    ear_open = compute_ear(open_eye)
    ear_closed = compute_ear(closed_eye)
    assert ear_open > 0.35
    assert ear_closed < 0.10


def test_top2_largest_faces_ignores_background_blinker(tmp_path: Path, monkeypatch):
    """Verify EAR rejection checks ONLY the 2 largest faces, ignoring a blinking 3rd background face."""
    from types import SimpleNamespace
    from backend.analyzer import LEFT_EYE_IDX, NOSE_TIP_IDX, RIGHT_EYE_IDX, PhotoAnalyzer

    def _make_face_landmarks(cx: float, cy: float, size: float, eyes_open: bool):
        # Build 478 normalized landmarks covering the bounding box + eye indices
        lms = [SimpleNamespace(x=cx, y=cy) for _ in range(478)]
        lms[0] = SimpleNamespace(x=cx - size / 2, y=cy - size / 2)
        lms[10] = SimpleNamespace(x=cx + size / 2, y=cy + size / 2)
        lms[NOSE_TIP_IDX] = SimpleNamespace(x=cx, y=cy)

        v = size * (0.06 if eyes_open else 0.008)
        w = size * 0.16
        # Left eye
        lx, ly = cx - size * 0.2, cy - size * 0.1
        left_coords = [
            (lx - w, ly), (lx - w * 0.3, ly - v), (lx + w * 0.3, ly - v),
            (lx + w, ly), (lx + w * 0.3, ly + v), (lx - w * 0.3, ly + v),
        ]
        for idx, (px, py) in zip(LEFT_EYE_IDX, left_coords):
            lms[idx] = SimpleNamespace(x=px, y=py)

        # Right eye
        rx, ry = cx + size * 0.2, cy - size * 0.1
        right_coords = [
            (rx - w, ry), (rx - w * 0.3, ry - v), (rx + w * 0.3, ry - v),
            (rx + w, ry), (rx + w * 0.3, ry + v), (rx - w * 0.3, ry + v),
        ]
        for idx, (px, py) in zip(RIGHT_EYE_IDX, right_coords):
            lms[idx] = SimpleNamespace(x=px, y=py)

        return lms

    img_path = tmp_path / "group_shot.jpg"
    _make_patterned_jpeg(img_path, seed=4, blur_ksize=0)

    # Case A: 2 large foreground faces with OPEN eyes + 1 tiny background face with CLOSED eyes
    fake_faces_a = [
        _make_face_landmarks(0.85, 0.25, 0.08, eyes_open=False),  # small background extra blinking
        _make_face_landmarks(0.32, 0.50, 0.28, eyes_open=True),   # large subject 1 (open)
        _make_face_landmarks(0.62, 0.50, 0.26, eyes_open=True),   # large subject 2 (open)
    ]

    with PhotoAnalyzer(max_faces=10) as analyzer:
        monkeypatch.setattr(
            analyzer._detector,
            "detect",
            lambda _mp_img: SimpleNamespace(face_landmarks=fake_faces_a),
        )
        res_a = analyzer.analyze_image(img_path, ear_threshold=0.20, sharpness_threshold=40.0)
        assert res_a["faces_total"] == 3
        assert res_a["faces_analyzed"] == 2
        assert res_a["eyes_closed"] is False
        assert "Olho fechado" not in res_a["badges"]
        assert res_a["sharpness_region"] == "face_eyes"
        # Top-2 flags assigned to the 2 largest faces only
        assert [f.is_top2 for f in res_a["faces"]] == [True, True, False]

        # Case B: 2nd largest foreground face blinks -> MUST flag Olho fechado
        fake_faces_b = [
            _make_face_landmarks(0.85, 0.25, 0.08, eyes_open=True),
            _make_face_landmarks(0.32, 0.50, 0.28, eyes_open=True),
            _make_face_landmarks(0.62, 0.50, 0.26, eyes_open=False),
        ]
        monkeypatch.setattr(
            analyzer._detector,
            "detect",
            lambda _mp_img: SimpleNamespace(face_landmarks=fake_faces_b),
        )
        res_b = analyzer.analyze_image(img_path, ear_threshold=0.20, sharpness_threshold=40.0)
        assert res_b["eyes_closed"] is True
        assert "Olho fechado" in res_b["badges"]


def test_laplacian_variance_sharp_vs_blurred(tmp_path: Path):
    sharp_jpg = tmp_path / "sharp.jpg"
    blur_jpg = tmp_path / "blur.jpg"
    _make_patterned_jpeg(sharp_jpg, seed=2, blur_ksize=0)
    _make_patterned_jpeg(blur_jpg, seed=2, blur_ksize=25)

    g_sharp = cv2.imread(str(sharp_jpg), cv2.IMREAD_GRAYSCALE)
    g_blur = cv2.imread(str(blur_jpg), cv2.IMREAD_GRAYSCALE)

    v_sharp = compute_laplacian_variance(g_sharp[180:420, 270:630])
    v_blur = compute_laplacian_variance(g_blur[180:420, 270:630])
    assert v_sharp > v_blur * 5.0


def test_grouping_splits_by_timestamp_and_phash():
    photos = [
        # Group 1: close timestamps + identical phash (sharpest should win)
        PhotoItem(
            id="p1",
            filename="IMG_0001.CR3",
            raw_path="/tmp/IMG_0001.CR3",
            extension=".CR3",
            exif=ExifMetadata(timestamp=1000.0),
            phash="ffffffff00000000",
            sharpness_score=90.0,
            is_blurry=False,
            eyes_closed=False,
            is_rejected=False,
        ),
        PhotoItem(
            id="p2",
            filename="IMG_0002.CR3",
            raw_path="/tmp/IMG_0002.CR3",
            extension=".CR3",
            exif=ExifMetadata(timestamp=1001.0),
            phash="ffffffff00000001",
            sharpness_score=240.0,
            is_blurry=False,
            eyes_closed=False,
            is_rejected=False,
        ),
        PhotoItem(
            id="p3",
            filename="IMG_0003.CR3",
            raw_path="/tmp/IMG_0003.CR3",
            extension=".CR3",
            exif=ExifMetadata(timestamp=1001.5),
            phash="ffffffff00000000",
            sharpness_score=260.0,
            is_blurry=False,
            eyes_closed=True,  # Eyes closed must NOT beat p2
            is_rejected=True,
        ),
        # Group 2: close timestamp (1.0s later) BUT completely different visual hash -> new group!
        PhotoItem(
            id="p4",
            filename="IMG_0004.CR3",
            raw_path="/tmp/IMG_0004.CR3",
            extension=".CR3",
            exif=ExifMetadata(timestamp=1002.5),
            phash="00000000ffffffff",
            sharpness_score=180.0,
            is_blurry=False,
            eyes_closed=False,
            is_rejected=False,
        ),
    ]

    grouped = group_and_preselect(photos, burst_seconds=3.0, phash_threshold=16)
    by_id = {p.id: p for p in grouped}

    assert by_id["p1"].group_id == 1
    assert by_id["p2"].group_id == 1
    assert by_id["p3"].group_id == 1
    assert by_id["p4"].group_id == 2

    # p2 is sharpest valid photo in Group 1; p4 is winner in Group 2
    assert by_id["p2"].is_highlight is True
    assert by_id["p1"].is_highlight is False
    assert by_id["p3"].is_highlight is False
    assert by_id["p4"].is_highlight is True


def test_full_end_to_end_exiftool_pipeline_move_and_undo(tmp_path: Path):
    exiftool_bin = find_exiftool()
    assert exiftool_bin is not None, "ExifTool deve estar instalado para o teste E2E"

    shoot_dir = tmp_path / "ensaio_canon"
    shoot_dir.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()

    # Build 3 synthetic previews:
    # Burst 1: IMG_001.CR2 (blurry) + IMG_002.CR2 (sharp, with .xmp sidecar)
    # Group 2: IMG_003.CR2 (different scene, sharp, 30s later)
    jpg_blur = staging / "blur.jpg"
    jpg_sharp1 = staging / "sharp1.jpg"
    jpg_sharp2 = staging / "sharp2.jpg"
    _make_patterned_jpeg(jpg_blur, seed=2, blur_ksize=29)
    _make_patterned_jpeg(jpg_sharp1, seed=2, blur_ksize=0)
    _make_patterned_jpeg(jpg_sharp2, seed=3, blur_ksize=0)

    _create_canon_raw_fixture(shoot_dir / "IMG_001.CR2", jpg_blur, "2026:12:07 14:10:00", exiftool_bin)
    _create_canon_raw_fixture(shoot_dir / "IMG_002.CR2", jpg_sharp1, "2026:12:07 14:10:01", exiftool_bin)
    _create_canon_raw_fixture(shoot_dir / "IMG_003.CR2", jpg_sharp2, "2026:12:07 14:10:35", exiftool_bin)

    # Add matching .xmp sidecars for IMG_002 (selected) and IMG_001 (not selected)
    (shoot_dir / "IMG_002.xmp").write_text("<x:xmpmeta>edit_002</x:xmpmeta>", encoding="utf-8")
    (shoot_dir / "IMG_001.xmp").write_text("<x:xmpmeta>edit_001</x:xmpmeta>", encoding="utf-8")

    # Run synchronous scan through the session orchestrator
    req = ScanRequest(
        root_dir=str(shoot_dir),
        burst_seconds=3.0,
        phash_threshold=16,
        ear_threshold=0.21,
        sharpness_threshold=50.0,
    )
    items = session.run_scan_sync(req)
    assert len(items) == 3

    # Verify hidden cache directory was created and populated
    cache_dir = shoot_dir / CACHE_DIR_NAME
    assert cache_dir.is_dir()
    assert len(list((cache_dir / "previews").glob("*.jpg"))) == 3
    assert len(list((cache_dir / "thumbs").glob("*.jpg"))) == 3

    by_name = {p.filename: p for p in items}
    # Burst grouping check
    assert by_name["IMG_001.CR2"].group_id == by_name["IMG_002.CR2"].group_id
    assert by_name["IMG_003.CR2"].group_id != by_name["IMG_002.CR2"].group_id

    # Blur & highlight pre-selection check
    assert by_name["IMG_001.CR2"].is_blurry is True
    assert "Borrada" in by_name["IMG_001.CR2"].badges
    assert by_name["IMG_001.CR2"].is_highlight is False

    assert by_name["IMG_002.CR2"].is_blurry is False
    assert "Foco OK" in by_name["IMG_002.CR2"].badges
    assert by_name["IMG_002.CR2"].is_highlight is True
    assert by_name["IMG_002.CR2"].has_xmp is True

    assert by_name["IMG_003.CR2"].is_highlight is True

    # Verify FastAPI endpoints
    client = TestClient(app)
    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["exiftool_available"] is True

    sess_resp = client.get("/api/session")
    assert sess_resp.status_code == 200
    assert sess_resp.json()["counts"]["highlights"] == 2
    assert sess_resp.json()["counts"]["total"] == 3

    # Verify cached image serving
    thumb_url = by_name["IMG_002.CR2"].thumb_url
    assert thumb_url is not None
    img_resp = client.get(thumb_url)
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"] == "image/jpeg"

    # Toggle IMG_003 off, then back on
    t1 = client.post("/api/highlight/toggle", json={"photo_id": by_name["IMG_003.CR2"].id})
    assert t1.status_code == 200
    assert t1.json()["is_highlight"] is False
    assert t1.json()["counts"]["highlights"] == 1

    # Move Highlights via API (only IMG_002.CR2 + IMG_002.xmp should move!)
    move_resp = client.post("/api/move-highlights", json={"root_dir": str(shoot_dir)})
    assert move_resp.status_code == 200
    move_data = move_resp.json()
    assert move_data["total_raw_moved"] == 1
    assert move_data["total_xmp_moved"] == 1
    assert move_data["cache_removed"] is True

    highlights_dir = shoot_dir / HIGHLIGHTS_DIR_NAME
    assert (highlights_dir / "IMG_002.CR2").is_file()
    assert (highlights_dir / "IMG_002.xmp").is_file()

    # Unselected files must stay untouched in root_dir
    assert (shoot_dir / "IMG_001.CR2").is_file()
    assert (shoot_dir / "IMG_001.xmp").is_file()
    assert (shoot_dir / "IMG_003.CR2").is_file()

    # Temporary .culling_cache must be deleted after move
    assert not cache_dir.exists()

    # undo_log.json must exist and contain exact records
    undo_log = shoot_dir / UNDO_LOG_FILENAME
    assert undo_log.is_file()
    log_json = json.loads(undo_log.read_text(encoding="utf-8"))
    assert log_json["total_raw_moved"] == 1
    assert log_json["total_xmp_moved"] == 1
    assert len(log_json["moved_files"]) == 2

    # Undo move via API
    undo_resp = client.post("/api/undo-move", json={"root_dir": str(shoot_dir)})
    assert undo_resp.status_code == 200
    assert undo_resp.json()["restored_count"] == 2

    # Everything restored cleanly
    assert (shoot_dir / "IMG_002.CR2").is_file()
    assert (shoot_dir / "IMG_002.xmp").is_file()
    assert not undo_log.exists()
    assert not highlights_dir.exists()
