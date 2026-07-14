#!/usr/bin/env python3

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys

from PIL import Image, ImageDraw

ROOT_DIR = Path("/Users/qian/Downloads/魔云腾")
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.xhs_avatar_provider import XHSAvatarProvider


OUTPUT_DIR = ROOT_DIR / "tmp" / "duitang-avatar-preview"
SPECS = [
    ("female", "22-25"),
    ("female", "25-28"),
    ("female", "30-35"),
    ("male", "22-25"),
    ("male", "25-28"),
    ("male", "30-35"),
]


def build_grid(cards: list[tuple[str, Image.Image]], cell_size: int = 260) -> Image.Image:
    cols = 3
    rows = (len(cards) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * cell_size, rows * (cell_size + 46)), color=(248, 244, 239))
    draw = ImageDraw.Draw(canvas)

    for index, (label, image) in enumerate(cards):
        row = index // cols
        col = index % cols
        x = col * cell_size
        y = row * (cell_size + 46)
        avatar = image.resize((cell_size - 24, cell_size - 24))
        canvas.paste(avatar, (x + 12, y + 12))
        draw.text((x + 14, y + cell_size + 4), label, fill=(45, 45, 45))
    return canvas


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    cards: list[tuple[str, Image.Image]] = []

    for gender, age_range in SPECS:
        batch = XHSAvatarProvider.fetch_batch(count=2, gender=gender, age_range=age_range)
        for index, item in enumerate(batch, start=1):
            image = Image.open(BytesIO(item.image_bytes)).convert("RGB")
            file_path = OUTPUT_DIR / f"{gender}-{age_range}-{index}.jpg"
            image.save(file_path, quality=92)
            label = f"{'女' if gender == 'female' else '男'} {age_range} #{index} · {item.tag}"
            cards.append((label, image))

    grid = build_grid(cards)
    grid_path = OUTPUT_DIR / "avatar_preview_grid.jpg"
    grid.save(grid_path, quality=92)
    print(grid_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
