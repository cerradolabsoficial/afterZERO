"""Unit and end-to-end tests for afterZERO 2.0 batch editing, XMP engine, photometry, and PWA."""

from __future__ import annotations

import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend.batch_editor import (
    EditOptions,
    PhotoEditPlan,
    _ScannedEditPhoto,
    apply_burst_smoothing,
    compute_adapted_sliders,
    compute_context_distance,
)
from backend.config import EDIT_BACKUP_DIR_NAME, EDIT_UNDO_LOG_FILENAME, find_exiftool
from backend.models import ExifMetadata
from backend.photometry import EditExifInfo, PhotometryFeatures
from backend.server import app, edit_session
from backend.xmp_engine import (
    build_adapted_xmp,
    create_minimal_xmp,
    is_edited_xmp,
    read_xmp_sliders,
)


def _create_raw_fixture(
    raw_path: Path,
    rgb_color: tuple[int, int, int],
    exif_datetime: str,
    exiftool_bin: str,
    flash: int = 0,
) -> None:
    """Create a TIFF-backed .CR2 fixture with embedded PreviewImage and EXIF metadata."""
    preview_jpg = raw_path.with_suffix(".tmp.jpg")
    arr = np.zeros((420, 620, 3), dtype=np.uint8)
    arr[:, :] = rgb_color
    # Add mild texture in center
    arr[120:300, 180:440] = np.clip(
        np.array(rgb_color, dtype=np.int16) + np.array([15, 10, 5]), 0, 255
    ).astype(np.uint8)
    Image.fromarray(arr).save(preview_jpg, format="JPEG", quality=92)

    base_tiff = Image.new("RGB", (64, 48), color=rgb_color)
    base_tiff.save(raw_path, format="TIFF")

    cmd = [
        exiftool_bin,
        "-overwrite_original",
        f"-PreviewImage<={preview_jpg}",
        f"-DateTimeOriginal={exif_datetime}",
        "-Model=Canon EOS R5",
        f"-Flash#={flash}",
        str(raw_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    preview_jpg.unlink(missing_ok=True)
    assert proc.returncode == 0, f"ExifTool fixture failed: {proc.stderr}"


def test_xmp_engine_parse_preserve_namespaces_and_clean_masks_crop(tmp_path: Path):
    sample_xmp = tmp_path / "IMG_0001.xmp"
    sample_xmp.write_text(
        """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    crs:RawFileName="IMG_0001.CR3"
    crs:HasSettings="True"
    crs:WhiteBalance="As Shot"
    crs:Temperature="5400"
    crs:Tint="+4"
    crs:Exposure2012="+0.50"
    crs:Highlights2012="-35"
    crs:Shadows2012="+40"
    crs:Whites2012="+10"
    crs:Blacks2012="-15"
    crs:Contrast2012="+12"
    crs:CameraProfile="Adobe Portrait"
    crs:HasCrop="True"
    crs:CropTop="0.1"
    crs:CropBottom="0.9">
   <crs:Look>
    <rdf:Description crs:Name="Minha Estética"/>
   </crs:Look>
   <crs:ToneCurvePV2012>
    <rdf:Seq><rdf:li>0, 0</rdf:li><rdf:li>255, 255</rdf:li></rdf:Seq>
   </crs:ToneCurvePV2012>
   <crs:MaskGroupBasedCorrections>
    <rdf:Seq><rdf:li>mask</rdf:li></rdf:Seq>
   </crs:MaskGroupBasedCorrections>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>""",
        encoding="utf-8",
    )

    assert is_edited_xmp(sample_xmp) is True
    sliders = read_xmp_sliders(sample_xmp)
    assert sliders["exposure"] == 0.50
    assert sliders["temperature"] == 5400
    assert sliders["tint"] == 4
    assert sliders["highlights"] == -35
    assert sliders["shadows"] == 40
    assert sliders["look_name"] == "Minha Estética"
    assert sliders["has_tone_curve"] is True
    assert sliders["has_local_masks"] is True
    assert sliders["has_crop"] is True

    # Build adapted XMP for IMG_0002.CR3
    out_xml = build_adapted_xmp(
        anchor_xmp_path=sample_xmp,
        target_raw_filename="IMG_0002.CR3",
        slider_overrides={
            "Exposure2012": 1.15,
            "Temperature": 6100,
            "Tint": -3,
            "Highlights2012": -45,
            "Shadows2012": 50,
            "Whites2012": 5,
            "Blacks2012": -10,
            "Contrast2012": 12,
        },
        copy_local_masks=False,
        copy_crop=False,
    )

    out_path = tmp_path / "IMG_0002.xmp"
    out_path.write_text(out_xml, encoding="utf-8")

    # Verify XML parses cleanly and preserves namespaces, look & tone curve, while stripping crop & masks
    ET.fromstring(out_xml)
    parsed = read_xmp_sliders(out_path)
    assert parsed["raw_file_name"] == "IMG_0002.CR3"
    assert parsed["white_balance"] == "Custom"
    assert parsed["exposure"] == 1.15
    assert parsed["temperature"] == 6100
    assert parsed["tint"] == -3
    assert parsed["look_name"] == "Minha Estética"
    assert parsed["has_tone_curve"] is True
    assert parsed["has_crop"] is False
    assert parsed["has_local_masks"] is False


def test_is_edited_xmp_ignores_rating_only_sidecar(tmp_path: Path):
    rating_only = tmp_path / "IMG_9999.xmp"
    rating_only.write_text(
        """<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
    xmp:Rating="5"
    crs:HasSettings="False"/>
 </rdf:RDF>
</x:xmpmeta>""",
        encoding="utf-8",
    )
    assert is_edited_xmp(rating_only) is False


def test_photometric_adaptation_exposure_wb_backlight_and_burst_smoothing():
    anchor_feat = PhotometryFeatures(
        y_p50=0.20,
        has_face=True,
        skin_y=0.25,
        skin_rg=1.20,
        skin_bg=0.80,
        skin_gm=1.00,
        scene_rg=1.10,
        scene_bg=0.85,
        scene_gm=1.00,
        backlight_stops=0.5,
        dynamic_range_stops=4.0,
        highlight_clip_ratio=0.01,
        shadow_crush_ratio=0.02,
        lab_hist=[0.04] * 24,
        flash_fired=False,
    )
    anchor_sliders = {
        "exposure": 0.40,
        "temperature": 5500,
        "tint": 2,
        "contrast": 10,
        "highlights": -20,
        "shadows": 25,
        "whites": 0,
        "blacks": -10,
    }
    opts = EditOptions()

    # Darker + cooler (bluer) + stronger backlight target photo
    dark_cool_feat = PhotometryFeatures(
        y_p50=0.10,
        has_face=True,
        skin_y=0.125,  # 1 stop darker than anchor skin_y=0.25
        skin_rg=1.00,
        skin_bg=1.15,  # Much higher B/G -> cooler light -> needs warmer Kelvin (>5500K)
        skin_gm=1.08,  # Slightly greener -> needs +Tint
        scene_rg=0.95,
        scene_bg=1.10,
        scene_gm=1.06,
        backlight_stops=2.2,  # Stronger backlight -> should lift Shadows
        dynamic_range_stops=5.2,
        highlight_clip_ratio=0.02,
        shadow_crush_ratio=0.05,
        lab_hist=[0.04] * 24,
        flash_fired=False,
    )
    pred_dark, deltas_dark = compute_adapted_sliders(
        dark_cool_feat, anchor_feat, anchor_sliders, opts
    )
    assert pred_dark["Exposure2012"] > anchor_sliders["exposure"] + 0.6
    assert pred_dark["Temperature"] > anchor_sliders["temperature"]
    assert pred_dark["Tint"] > anchor_sliders["tint"]
    assert pred_dark["Shadows2012"] > anchor_sliders["shadows"]
    assert deltas_dark["exposure"] > 0

    # Brighter target photo -> lower Exposure2012
    bright_feat = anchor_feat.model_copy(update={"y_p50": 0.40, "skin_y": 0.50})
    pred_bright, _ = compute_adapted_sliders(bright_feat, anchor_feat, anchor_sliders, opts)
    assert pred_bright["Exposure2012"] < anchor_sliders["exposure"]

    # Context distance penalizes flash mismatch and triggers orphan
    flash_feat = anchor_feat.model_copy(
        update={"flash_fired": True, "lab_hist": [0.12] * 8 + [0.0] * 16}
    )
    dist, reason = compute_context_distance(flash_feat, 2000.0, anchor_feat, 1000.0)
    assert dist > 0.62
    assert reason is not None

    # Burst smoothing pulls outlier frame toward burst median
    scanned_anchor = _ScannedEditPhoto(
        photo_id="a1",
        raw_path=Path("/tmp/a1.CR3"),
        xmp_path=Path("/tmp/a1.xmp"),
        is_anchor=True,
        anchor_sliders=anchor_sliders,
        thumb_url=None,
        preview_url=None,
        edit_exif=EditExifInfo(),
        features=anchor_feat,
    )
    p1 = PhotoEditPlan(
        photo_id="p1",
        filename="IMG_01.CR3",
        assigned_anchor_id="a1",
        exif=ExifMetadata(timestamp=100.0),
        predicted_sliders={"Exposure2012": 0.50, "Temperature": 5500, "Tint": 0, "Highlights2012": -20, "Shadows2012": 20},
        deltas={"exposure": 0.10, "temperature": 0, "tint": -2, "highlights": 0, "shadows": -5},
    )
    p2 = PhotoEditPlan(
        photo_id="p2",
        filename="IMG_02.CR3",
        assigned_anchor_id="a1",
        exif=ExifMetadata(timestamp=101.0),
        predicted_sliders={"Exposure2012": 0.50, "Temperature": 5500, "Tint": 0, "Highlights2012": -20, "Shadows2012": 20},
        deltas={"exposure": 0.10, "temperature": 0, "tint": -2, "highlights": 0, "shadows": -5},
    )
    p3 = PhotoEditPlan(
        photo_id="p3",
        filename="IMG_03.CR3",
        assigned_anchor_id="a1",
        exif=ExifMetadata(timestamp=102.0),
        predicted_sliders={"Exposure2012": 1.30, "Temperature": 6300, "Tint": 8, "Highlights2012": -40, "Shadows2012": 40},
        deltas={"exposure": 0.90, "temperature": 800, "tint": 6, "highlights": -20, "shadows": 15},
    )
    apply_burst_smoothing([p1, p2, p3], {"a1": scanned_anchor}, burst_seconds=6.0)
    # p3's outlier exposure should move closer to burst median (0.50)
    assert p3.predicted_sliders["Exposure2012"] < 1.10
    assert p3.predicted_sliders["Temperature"] < 6100


def test_end_to_end_batch_edit_api_apply_backup_and_undo(tmp_path: Path):
    exiftool_bin = find_exiftool()
    assert exiftool_bin is not None

    album = tmp_path / "highlights"
    album.mkdir()

    # Anchor 1: warm indoor skin-like tone + edited XMP
    _create_raw_fixture(album / "IMG_001.CR2", (150, 120, 95), "2026:12:09 15:00:00", exiftool_bin, flash=0)
    (album / "IMG_001.xmp").write_text(
        create_minimal_xmp(
            "IMG_001.CR2",
            exposure=0.45,
            temperature=5600,
            tint=4,
            highlights=-25,
            shadows=30,
            extra_attrs={"CameraProfile": "Adobe Portrait"},
        ),
        encoding="utf-8",
    )

    # Target 1: darker frame without XMP
    _create_raw_fixture(album / "IMG_002.CR2", (75, 65, 60), "2026:12:09 15:00:05", exiftool_bin, flash=0)

    # Target 2: frame with pre-existing non-edited XMP (HasSettings=False)
    _create_raw_fixture(album / "IMG_003.CR2", (145, 118, 92), "2026:12:09 15:00:08", exiftool_bin, flash=0)
    old_xmp_text = create_minimal_xmp("IMG_003.CR2", has_settings=False)
    (album / "IMG_003.xmp").write_text(old_xmp_text, encoding="utf-8")

    # Run synchronous scan
    from backend.batch_editor import EditScanRequest

    payload = edit_session.run_scan_sync(EditScanRequest(root_dir=str(album)))
    assert payload["counts"]["anchors"] == 1
    assert payload["counts"]["targets"] == 2

    client = TestClient(app)

    # Check PWA & helper endpoints
    assert client.get("/manifest.json").status_code == 404  # PWA removido
    assert client.get("/sw.js").status_code == 404
    drives_resp = client.get("/api/drives")
    assert drives_resp.status_code == 200
    assert "drives" in drives_resp.json()

    # Preview recalculation with overwrite_existing_xmp=True
    preview_resp = client.post(
        "/api/edit/preview-plan",
        json={"options": {"overwrite_existing_xmp": True, "strength": "balanced"}},
    )
    assert preview_resp.status_code == 200
    assert preview_resp.json()["counts"]["selected"] == 2

    # Apply edits
    apply_resp = client.post(
        "/api/edit/apply",
        json={
            "root_dir": str(album),
            "options": {"overwrite_existing_xmp": True, "strength": "balanced"},
        },
    )
    assert apply_resp.status_code == 200
    apply_data = apply_resp.json()
    assert apply_data["total_created"] == 1
    assert apply_data["total_overwritten"] == 1
    assert (album / "IMG_002.xmp").is_file()
    assert (album / EDIT_UNDO_LOG_FILENAME).is_file()
    assert (album / EDIT_BACKUP_DIR_NAME).is_dir()

    # Verify generated XMP preserves CameraProfile and updates RawFileName
    img2_sliders = read_xmp_sliders(album / "IMG_002.xmp")
    assert img2_sliders["raw_file_name"] == "IMG_002.CR2"
    assert img2_sliders["camera_profile"] == "Adobe Portrait"
    assert img2_sliders["exposure"] > 0.45

    # Anchor XMP must remain untouched
    anchor_sliders = read_xmp_sliders(album / "IMG_001.xmp")
    assert anchor_sliders["exposure"] == 0.45

    # Undo batch edit
    undo_resp = client.post("/api/edit/undo", json={"root_dir": str(album)})
    assert undo_resp.status_code == 200
    undo_data = undo_resp.json()
    assert undo_data["deleted_count"] == 1
    assert undo_data["restored_count"] == 1

    # IMG_002.xmp removed, IMG_003.xmp restored to original, undo log cleaned
    assert not (album / "IMG_002.xmp").exists()
    assert (album / "IMG_003.xmp").read_text(encoding="utf-8") == old_xmp_text
    assert not (album / EDIT_UNDO_LOG_FILENAME).exists()
