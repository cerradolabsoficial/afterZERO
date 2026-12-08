"""Pydantic models for afterZERO API and internal data transfer."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

from backend.config import (
    DEFAULT_BURST_SECONDS,
    DEFAULT_EAR_THRESHOLD,
    DEFAULT_PHASH_THRESHOLD,
    DEFAULT_SHARPNESS_THRESHOLD,
)


class ScanRequest(BaseModel):
    root_dir: str = Field(..., description="Caminho absoluto da pasta com arquivos .CR2/.CR3")
    burst_seconds: float = Field(DEFAULT_BURST_SECONDS, ge=0.1, le=60.0)
    phash_threshold: int = Field(DEFAULT_PHASH_THRESHOLD, ge=0, le=64)
    ear_threshold: float = Field(DEFAULT_EAR_THRESHOLD, ge=0.05, le=0.45)
    sharpness_threshold: float = Field(DEFAULT_SHARPNESS_THRESHOLD, ge=5.0, le=1000.0)


class FaceMetrics(BaseModel):
    bbox: list[float] = Field(
        ..., description="Normalized [x1, y1, x2, y2] face bounding box in [0, 1]"
    )
    area: float
    left_ear: float
    right_ear: float
    ear: float
    eyes_closed: bool
    is_top2: bool
    sharpness: float = 0.0
    eye_points: list[list[float]] = Field(default_factory=list)


class ExifMetadata(BaseModel):
    timestamp: Optional[float] = None
    timestamp_iso: Optional[str] = None
    camera_model: Optional[str] = None
    lens_model: Optional[str] = None
    f_number: Optional[float] = None
    exposure_time: Optional[str] = None
    iso: Optional[int] = None
    focal_length: Optional[float] = None
    orientation: int = 1


class PhotoItem(BaseModel):
    id: str
    filename: str
    raw_path: str
    extension: str
    has_xmp: bool = False
    xmp_filenames: list[str] = Field(default_factory=list)
    preview_relpath: Optional[str] = None
    thumb_relpath: Optional[str] = None
    preview_url: Optional[str] = None
    thumb_url: Optional[str] = None
    width: int = 0
    height: int = 0

    exif: ExifMetadata = Field(default_factory=ExifMetadata)
    phash: Optional[str] = None

    # Grouping
    group_id: int = 1
    group_index: int = 0
    group_size: int = 1

    # Technical analysis
    faces_total: int = 0
    faces_analyzed: int = 0
    faces: list[FaceMetrics] = Field(default_factory=list)
    min_ear: Optional[float] = None
    eyes_closed: bool = False
    sharpness_score: float = 0.0
    sharpness_region: Literal["face_eyes", "center", "none"] = "none"
    is_blurry: bool = False
    quality_score: float = 0.0

    # Diagnostics & selection
    badges: list[str] = Field(default_factory=list)
    is_rejected: bool = False
    auto_selected: bool = False
    is_highlight: bool = False
    extraction_error: Optional[str] = None


class ToggleHighlightRequest(BaseModel):
    photo_id: str
    is_highlight: Optional[bool] = None


class BulkHighlightRequest(BaseModel):
    photo_ids: list[str]
    is_highlight: bool


class MoveHighlightsRequest(BaseModel):
    root_dir: str
    photo_ids: Optional[list[str]] = None


class UndoMoveRequest(BaseModel):
    root_dir: str


class JobProgress(BaseModel):
    status: Literal["idle", "running", "completed", "error"] = "idle"
    phase: str = ""
    current: int = 0
    total: int = 0
    percent: float = 0.0
    message: str = ""
    error: Optional[str] = None
    elapsed_seconds: float = 0.0
