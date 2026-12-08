"""Technical photo analysis: MediaPipe FaceLandmarker EAR (top 2 faces) & Laplacian sharpness."""

from __future__ import annotations

import math
import urllib.request
from pathlib import Path
from typing import Optional

import cv2
import imagehash
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision
from PIL import Image

from backend.config import (
    DEFAULT_ANALYSIS_MAX_DIM,
    DEFAULT_EAR_THRESHOLD,
    DEFAULT_LAPLACIAN_REF_WIDTH,
    DEFAULT_SHARPNESS_THRESHOLD,
    FACE_LANDMARKER_MODEL_PATH,
    FACE_LANDMARKER_MODEL_URL,
)
from backend.models import FaceMetrics

# MediaPipe Face Mesh / FaceLandmarker 468/478-landmark eye indices (Soukupová & Čech EAR)
LEFT_EYE_IDX = [33, 160, 158, 133, 153, 144]
RIGHT_EYE_IDX = [362, 385, 387, 263, 373, 380]
NOSE_TIP_IDX = 1


def ensure_face_landmarker_model() -> Path:
    """Ensure the MediaPipe face_landmarker.task model file exists locally."""
    if FACE_LANDMARKER_MODEL_PATH.exists() and FACE_LANDMARKER_MODEL_PATH.stat().st_size > 100_000:
        return FACE_LANDMARKER_MODEL_PATH

    FACE_LANDMARKER_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(FACE_LANDMARKER_MODEL_URL, FACE_LANDMARKER_MODEL_PATH)
    return FACE_LANDMARKER_MODEL_PATH


def compute_ear(points: list[tuple[float, float]]) -> float:
    """
    Compute Eye Aspect Ratio (EAR) from 6 eye landmarks in pixel coordinates:
      p0: outer/inner corner, p1: upper1, p2: upper2,
      p3: opposite corner,   p4: lower2, p5: lower1
    EAR = (||p1 - p5|| + ||p2 - p4||) / (2 * ||p0 - p3||)
    """
    if len(points) != 6:
        return 0.0
    p0, p1, p2, p3, p4, p5 = points
    v1 = math.hypot(p1[0] - p5[0], p1[1] - p5[1])
    v2 = math.hypot(p2[0] - p4[0], p2[1] - p4[1])
    horiz = math.hypot(p0[0] - p3[0], p0[1] - p3[1])
    if horiz <= 1e-6:
        return 0.0
    return (v1 + v2) / (2.0 * horiz)


def compute_laplacian_variance(gray_roi: np.ndarray) -> float:
    """Compute focus sharpness via Variance of Laplacian on a grayscale ROI."""
    if gray_roi is None or gray_roi.size == 0:
        return 0.0
    h, w = gray_roi.shape[:2]
    if h < 8 or w < 8:
        return 0.0
    lap = cv2.Laplacian(gray_roi, cv2.CV_64F)
    return float(lap.var())


def _resize_max_dim(img_rgb: np.ndarray, max_dim: int) -> np.ndarray:
    h, w = img_rgb.shape[:2]
    longest = max(h, w)
    if longest <= max_dim:
        return img_rgb
    scale = max_dim / float(longest)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(img_rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _resize_to_ref_width(gray: np.ndarray, ref_width: int) -> np.ndarray:
    h, w = gray.shape[:2]
    if w == ref_width or w <= 0:
        return gray
    scale = ref_width / float(w)
    new_h = max(1, int(round(h * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    return cv2.resize(gray, (ref_width, new_h), interpolation=interp)


def _clamp_box(x1: int, y1: int, x2: int, y2: int, w: int, h: int) -> tuple[int, int, int, int]:
    return (
        max(0, min(w - 1, x1)),
        max(0, min(h - 1, y1)),
        max(0, min(w, x2)),
        max(0, min(h, y2)),
    )


class PhotoAnalyzer:
    """Reusable MediaPipe FaceLandmarker + OpenCV Laplacian + pHash analyzer."""

    def __init__(self, max_faces: int = 10) -> None:
        model_path = ensure_face_landmarker_model()
        base_options = mp_python.BaseOptions(model_asset_path=str(model_path))
        options = vision.FaceLandmarkerOptions(
            base_options=base_options,
            running_mode=vision.RunningMode.IMAGE,
            output_face_blendshapes=False,
            output_facial_transformation_matrixes=False,
            num_faces=max_faces,
            min_face_detection_confidence=0.35,
            min_face_presence_confidence=0.35,
        )
        self._detector = vision.FaceLandmarker.create_from_options(options)

    def close(self) -> None:
        if self._detector is not None:
            self._detector.close()
            self._detector = None

    def __enter__(self) -> "PhotoAnalyzer":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def analyze_image(
        self,
        preview_path: Path,
        ear_threshold: float = DEFAULT_EAR_THRESHOLD,
        sharpness_threshold: float = DEFAULT_SHARPNESS_THRESHOLD,
    ) -> dict:
        """
        Analyze a single extracted JPEG preview:
          - Perceptual hash (64-bit pHash)
          - Face detection + Eye Aspect Ratio (EAR) strictly on the 2 largest faces
          - Variance of Laplacian sharpness on face/eyes ROI (or center crop if no faces)
        """
        with Image.open(preview_path) as pil_img:
            if pil_img.mode != "RGB":
                pil_img = pil_img.convert("RGB")
            phash_str = str(imagehash.phash(pil_img))
            img_rgb = np.asarray(pil_img)

        orig_h, orig_w = img_rgb.shape[:2]

        # Downscale for MediaPipe inference while preserving good detail for medium shots
        detect_rgb = _resize_max_dim(img_rgb, DEFAULT_ANALYSIS_MAX_DIM)
        det_h, det_w = detect_rgb.shape[:2]

        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(detect_rgb))
        result = self._detector.detect(mp_image)

        # Normalized grayscale for consistent Laplacian sharpness across camera resolutions
        gray_full = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)
        gray_ref = _resize_to_ref_width(gray_full, DEFAULT_LAPLACIAN_REF_WIDTH)
        ref_h, ref_w = gray_ref.shape[:2]

        raw_faces: list[dict] = []
        if result and result.face_landmarks:
            for landmarks in result.face_landmarks:
                xs = [lm.x for lm in landmarks]
                ys = [lm.y for lm in landmarks]
                x1 = max(0.0, min(xs))
                y1 = max(0.0, min(ys))
                x2 = min(1.0, max(xs))
                y2 = min(1.0, max(ys))
                area = max(0.0, (x2 - x1) * (y2 - y1))

                # Convert eye landmarks to pixel space of detect_rgb for true geometric EAR
                left_pts = [(landmarks[i].x * det_w, landmarks[i].y * det_h) for i in LEFT_EYE_IDX]
                right_pts = [(landmarks[i].x * det_w, landmarks[i].y * det_h) for i in RIGHT_EYE_IDX]
                left_ear = compute_ear(left_pts)
                right_ear = compute_ear(right_pts)

                # Handle steep side profiles where one eye is foreshortened
                nose_x = landmarks[NOSE_TIP_IDX].x
                left_outer_x = landmarks[33].x
                right_outer_x = landmarks[263].x
                d_left = abs(nose_x - left_outer_x)
                d_right = abs(right_outer_x - nose_x)
                yaw_ratio = max(d_left, d_right) / max(min(d_left, d_right), 1e-4)

                if yaw_ratio > 2.6:
                    effective_ear = max(left_ear, right_ear)
                else:
                    effective_ear = (left_ear + right_ear) / 2.0

                # Normalized eye points for optional UI inspection overlay
                eye_norm_pts = [
                    [round(landmarks[i].x, 4), round(landmarks[i].y, 4)]
                    for i in (LEFT_EYE_IDX + RIGHT_EYE_IDX)
                ]

                raw_faces.append(
                    {
                        "bbox": [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)],
                        "area": area,
                        "left_ear": left_ear,
                        "right_ear": right_ear,
                        "ear": effective_ear,
                        "eye_norm_pts": eye_norm_pts,
                    }
                )

        # Sort faces by bounding box area descending so index 0 and 1 are the 2 largest faces
        raw_faces.sort(key=lambda f: f["area"], reverse=True)

        faces_metrics: list[FaceMetrics] = []
        top2_ears: list[float] = []
        top2_sharpness_weighted: list[tuple[float, float]] = []
        eyes_closed_any_top2 = False

        for idx, f in enumerate(raw_faces):
            is_top2 = idx < 2
            face_eyes_closed = bool(f["ear"] < ear_threshold) if is_top2 else False
            face_sharp = 0.0

            if is_top2:
                top2_ears.append(f["ear"])
                if face_eyes_closed:
                    eyes_closed_any_top2 = True

                # Compute Laplacian variance on face + eyes ROI
                bx1, by1, bx2, by2 = f["bbox"]
                fx1, fy1, fx2, fy2 = _clamp_box(
                    int(bx1 * ref_w), int(by1 * ref_h), int(bx2 * ref_w), int(by2 * ref_h), ref_w, ref_h
                )
                face_roi = gray_ref[fy1:fy2, fx1:fx2]
                face_var = compute_laplacian_variance(face_roi)

                # Tighter eye-region ROI with padding around all 12 eye landmarks
                ex_vals = [pt[0] for pt in f["eye_norm_pts"]]
                ey_vals = [pt[1] for pt in f["eye_norm_pts"]]
                pad_x = max(0.015, (bx2 - bx1) * 0.08)
                pad_y = max(0.015, (by2 - by1) * 0.08)
                ex1, ey1, ex2, ey2 = _clamp_box(
                    int((min(ex_vals) - pad_x) * ref_w),
                    int((min(ey_vals) - pad_y) * ref_h),
                    int((max(ex_vals) + pad_x) * ref_w),
                    int((max(ey_vals) + pad_y) * ref_h),
                    ref_w,
                    ref_h,
                )
                eye_roi = gray_ref[ey1:ey2, ex1:ex2]
                eye_var = compute_laplacian_variance(eye_roi)

                if eye_var > 0 and face_var > 0:
                    face_sharp = 0.65 * eye_var + 0.35 * face_var
                else:
                    face_sharp = max(eye_var, face_var)

                top2_sharpness_weighted.append((face_sharp, max(f["area"], 1e-6)))

            faces_metrics.append(
                FaceMetrics(
                    bbox=f["bbox"],
                    area=round(f["area"], 5),
                    left_ear=round(f["left_ear"], 4),
                    right_ear=round(f["right_ear"], 4),
                    ear=round(f["ear"], 4),
                    eyes_closed=face_eyes_closed,
                    is_top2=is_top2,
                    sharpness=round(face_sharp, 2),
                    eye_points=f["eye_norm_pts"] if is_top2 else [],
                )
            )

        if top2_sharpness_weighted:
            total_w = sum(w for _, w in top2_sharpness_weighted)
            sharpness_score = sum(s * w for s, w in top2_sharpness_weighted) / total_w
            sharpness_region = "face_eyes"
            min_ear: Optional[float] = round(min(top2_ears), 4)
        else:
            # No faces detected: compute Laplacian variance on the central 40% x 40% crop
            cx1, cy1, cx2, cy2 = _clamp_box(
                int(ref_w * 0.30),
                int(ref_h * 0.30),
                int(ref_w * 0.70),
                int(ref_h * 0.70),
                ref_w,
                ref_h,
            )
            center_roi = gray_ref[cy1:cy2, cx1:cx2]
            sharpness_score = compute_laplacian_variance(center_roi)
            sharpness_region = "center"
            min_ear = None

        sharpness_score = round(sharpness_score, 2)
        is_blurry = sharpness_score < sharpness_threshold

        # Build discrete user-facing diagnostic badges
        badges: list[str] = []
        if eyes_closed_any_top2:
            badges.append("Olho fechado")
        if is_blurry:
            badges.append("Borrada")
        else:
            badges.append("Foco OK")

        is_rejected = eyes_closed_any_top2 or is_blurry

        return {
            "width": orig_w,
            "height": orig_h,
            "phash": phash_str,
            "faces_total": len(faces_metrics),
            "faces_analyzed": min(2, len(faces_metrics)),
            "faces": faces_metrics,
            "min_ear": min_ear,
            "eyes_closed": eyes_closed_any_top2,
            "sharpness_score": sharpness_score,
            "sharpness_region": sharpness_region,
            "is_blurry": is_blurry,
            "badges": badges,
            "is_rejected": is_rejected,
        }
