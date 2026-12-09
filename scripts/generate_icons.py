#!/usr/bin/env python3
"""Generate crisp darkroom PWA PNG icons and macOS iconset PNGs for afterZERO."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent.parent
ICONS_DIR = BASE_DIR / "frontend" / "icons"


def draw_afterzero_icon(size: int) -> Image.Image:
    """Draw a high-resolution darkroom squircle icon with golden star & aperture accent."""
    scale = 2
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.04)
    radius = int(s * 0.22)

    # Darkroom squircle base
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        fill=(15, 17, 22, 255),
        outline=(52, 58, 74, 255),
        width=max(2, s // 64),
    )

    # Inner subtle metallic lens ring
    cx, cy = s / 2.0, s / 2.0
    ring_r = s * 0.34
    ring_w = max(2, s // 28)
    draw.ellipse(
        [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
        outline=(245, 184, 46, 95),
        width=ring_w,
    )

    # Inner dark circle
    inner_r = s * 0.27
    draw.ellipse(
        [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r],
        fill=(24, 27, 35, 255),
        outline=(74, 82, 102, 180),
        width=max(1, s // 96),
    )

    # Golden 5-point star in center (afterZERO signature)
    outer_r = s * 0.19
    inner_star_r = s * 0.082
    pts = []
    for i in range(10):
        angle = -math.pi / 2.0 + i * (math.pi / 5.0)
        r = outer_r if i % 2 == 0 else inner_star_r
        pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(pts, fill=(245, 184, 46, 255))

    # Small warm accent dot (representing AI color/tone calibration)
    dot_r = s * 0.045
    dx = cx + s * 0.24
    dy = cy - s * 0.24
    draw.ellipse(
        [dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r],
        fill=(34, 197, 94, 255),
        outline=(15, 17, 22, 255),
        width=max(1, s // 64),
    )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    for sz, name in [
        (192, "icon-192.png"),
        (512, "icon-512.png"),
        (180, "apple-touch-icon.png"),
    ]:
        out = ICONS_DIR / name
        draw_afterzero_icon(sz).save(out, format="PNG")
        print(f"Generated {out}")


if __name__ == "__main__":
    main()
