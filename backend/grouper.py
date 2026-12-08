"""Burst/sequence grouping (EXIF timestamp + Perceptual Hash) and auto-highlight ranking."""

from __future__ import annotations

import math
from typing import Optional

import imagehash

from backend.config import DEFAULT_BURST_SECONDS, DEFAULT_PHASH_THRESHOLD
from backend.models import PhotoItem


def phash_distance(hash_a: Optional[str], hash_b: Optional[str]) -> Optional[int]:
    """Compute Hamming distance between two hex-encoded perceptual hashes."""
    if not hash_a or not hash_b:
        return None
    try:
        ha = imagehash.hex_to_hash(hash_a)
        hb = imagehash.hex_to_hash(hash_b)
        return int(ha - hb)
    except Exception:
        return None


def compute_quality_score(photo: PhotoItem) -> float:
    """
    Compute a composite quality score used to rank photos within a burst group.
    Priority order:
      1. Open eyes (or no faces) + sharp focus
      2. Higher focus sharpness (log-scaled + linear blend so minor noise doesn't dominate)
      3. Higher EAR openness among top 2 faces (more alert, natural eyes)
    """
    if photo.extraction_error:
        return -10_000.0

    score = 0.0

    # Tier bonuses ensure valid photos always outrank defective ones
    if not photo.eyes_closed:
        score += 1000.0
    if not photo.is_blurry:
        score += 500.0

    # Sharpness contribution (capped gracefully so extreme sharpening artifacts don't distort)
    sharp = max(0.0, photo.sharpness_score)
    score += min(sharp, 800.0) * 0.4 + math.log1p(sharp) * 25.0

    # Eye openness bonus when faces are present
    if photo.min_ear is not None:
        # Typical open EAR is 0.24 - 0.36
        ear_clamped = min(max(photo.min_ear, 0.0), 0.40)
        score += ear_clamped * 300.0

    return round(score, 2)


def group_and_preselect(
    photos: list[PhotoItem],
    burst_seconds: float = DEFAULT_BURST_SECONDS,
    phash_threshold: int = DEFAULT_PHASH_THRESHOLD,
) -> list[PhotoItem]:
    """
    1. Sort photos chronologically by EXIF timestamp (tie-break by filename).
    2. Group consecutive photos whose EXIF timestamp delta <= burst_seconds
       AND perceptual hash Hamming distance <= phash_threshold.
    3. Compute quality scores and automatically pre-mark the best photo of each group
       as Highlight (5 estrelas), leaving all other photos unmarked.
    """
    if not photos:
        return []

    sorted_photos = sorted(
        photos,
        key=lambda p: (
            p.exif.timestamp if p.exif.timestamp is not None else float("inf"),
            p.filename.lower(),
        ),
    )

    # Assign burst groups
    groups: list[list[PhotoItem]] = []
    current_group: list[PhotoItem] = [sorted_photos[0]]

    for photo in sorted_photos[1:]:
        prev = current_group[-1]
        same_group = False

        if prev.exif.timestamp is not None and photo.exif.timestamp is not None:
            dt = abs(photo.exif.timestamp - prev.exif.timestamp)
            if dt <= burst_seconds:
                dist = phash_distance(prev.phash, photo.phash)
                if dist is not None and dist <= phash_threshold:
                    same_group = True

        if same_group:
            current_group.append(photo)
        else:
            groups.append(current_group)
            current_group = [photo]

    groups.append(current_group)

    # Score and pre-select best photo per group
    ordered_result: list[PhotoItem] = []
    for group_idx, group in enumerate(groups, start=1):
        group_size = len(group)
        for pos, photo in enumerate(group):
            photo.group_id = group_idx
            photo.group_index = pos
            photo.group_size = group_size
            photo.quality_score = compute_quality_score(photo)
            photo.auto_selected = False
            photo.is_highlight = False

        # Pick best valid (non-rejected) photo in the group as Highlight (5 estrelas)
        valid_candidates = [p for p in group if not p.is_rejected and not p.extraction_error]
        if valid_candidates:
            winner = max(valid_candidates, key=lambda p: p.quality_score)
            winner.auto_selected = True
            winner.is_highlight = True

        ordered_result.extend(group)

    return ordered_result
