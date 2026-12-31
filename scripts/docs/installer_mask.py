"""Cover the installer path with opaque mosaic tiles, preserving the field border."""

from __future__ import annotations

import random

from PIL import Image


def mask_install_path(image: Image.Image, field: tuple[int, int, int, int]) -> None:
    left, top, right, bottom = field
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
        raise ValueError("Install folder field outside screenshot")
    if right - left < image.width // 3 or bottom - top < 8:
        raise ValueError("Unexpected install folder field size")

    # Never sample the path itself: even the shape and length of the text stay private.
    width, height = right - left - 4, bottom - top - 4
    tiles = Image.new("RGB", (max(1, round(width * 4 / height)), 4))
    palette = [(39, 61, 81), (54, 83, 110), (61, 99, 133), (73, 117, 156), (89, 134, 171)]
    tiles.putdata(random.Random(0).choices(palette, k=tiles.width * tiles.height))
    image.paste(tiles.resize((width, height), Image.Resampling.NEAREST), (left + 2, top + 2))
