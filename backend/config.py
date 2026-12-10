"""Configuration, defaults, and tool discovery for afterZERO."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
MODELS_DIR = BASE_DIR / "models"
FACE_LANDMARKER_MODEL_PATH = MODELS_DIR / "face_landmarker.task"
FACE_LANDMARKER_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/latest/face_landmarker.task"
)

CACHE_DIR_NAME = ".culling_cache"
HIGHLIGHTS_DIR_NAME = "highlights"
UNDO_LOG_FILENAME = "undo_log.json"

SUPPORTED_RAW_EXTENSIONS = {".cr2", ".cr3"}
SUPPORTED_EDIT_RAW_EXTENSIONS = {
    ".cr2",
    ".cr3",
    ".dng",
    ".arw",
    ".nef",
    ".raf",
    ".orf",
    ".rw2",
}

# Batch editing constants
EDIT_BACKUP_DIR_NAME = ".afterzero_edit_backup"
EDIT_UNDO_LOG_FILENAME = "edit_undo_log.json"
DEFAULT_EDIT_BURST_SECONDS = 6.0
DEFAULT_ORPHAN_DISTANCE_THRESHOLD = 0.62
EDIT_STRENGTH_MULTIPLIERS = {
    "soft": 0.65,
    "balanced": 1.0,
    "strong": 1.25,
}

# Default processing parameters
DEFAULT_BURST_SECONDS = 3.0
DEFAULT_PHASH_THRESHOLD = 16
DEFAULT_EAR_THRESHOLD = 0.21
DEFAULT_SHARPNESS_THRESHOLD = 65.0
DEFAULT_THUMB_MAX_SIZE = 640
DEFAULT_ANALYSIS_MAX_DIM = 1400
DEFAULT_LAPLACIAN_REF_WIDTH = 1200


def find_exiftool() -> str | None:
    """Locate exiftool executable on PATH or standard macOS/Linux paths."""
    env_path = os.environ.get("AFTERZERO_EXIFTOOL")
    if env_path and os.path.isfile(env_path) and os.access(env_path, os.X_OK):
        return env_path
    found = shutil.which("exiftool")
    if found:
        return found

    candidates = [
        "/opt/homebrew/bin/exiftool",
        "/usr/local/bin/exiftool",
        "/usr/bin/exiftool",
    ]
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None
