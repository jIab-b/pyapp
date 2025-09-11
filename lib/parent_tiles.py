from io import BytesIO
from typing import Optional
from PIL import Image
import os
from pathlib import Path

from .coords import TILE
from .storage import read_tile_file_map, write_tile_file_map
from .db import get_tile_map, upsert_tile_map
from .hashing import blake2s_hex, hash_tile_payload

# Default tile path: allow env override, else resolve relative to the project root.
# file is at project_root/lib/parent_tiles.py → project root is parent of parent.
DEFAULT_TILE_PATH = os.environ.get("DEFAULT_TILE_PATH") or str((Path(__file__).resolve().parent.parent / "public" / "default-tile.webp"))


def _load_default_tile() -> Image.Image:
    p = Path(DEFAULT_TILE_PATH)
    if not p.exists():
        # Create a gray placeholder if default missing
        img = Image.new("RGBA", (TILE, TILE), (230, 230, 230, 255))
        return img
    with Image.open(p).convert("RGBA") as im:
        return im.resize((TILE, TILE))


def generate_parent_tile_map(map_id: str, z: int, x: int, y: int) -> Optional[bytes]:
    # Load 4 children (z+1)
    children = [
        (x * 2, y * 2), (x * 2 + 1, y * 2),
        (x * 2, y * 2 + 1), (x * 2 + 1, y * 2 + 1),
    ]
    bufs = [read_tile_file_map(map_id, z + 1, cx, cy) for (cx, cy) in children]
    if not any(bufs):
        return None

    default_tile = _load_default_tile()
    # Prepare a bordered version for EMPTY children (visual grid guidance)
    bordered_default = default_tile.copy()
    from PIL import ImageDraw as _ImageDraw  # local import to avoid polluting globals
    _draw = _ImageDraw.Draw(bordered_default)
    _draw.rectangle([0, 0, TILE - 1, TILE - 1], outline=(0, 0, 0, 255), width=1)

    tiles = []
    for b in bufs:
        if b:
            with Image.open(BytesIO(b)).convert("RGBA") as im:
                tiles.append(im.resize((TILE, TILE)))
        else:
            tiles.append(bordered_default.copy())

    # Compose 2x2 → 512x512 → downscale to 256x256
    canvas = Image.new("RGBA", (TILE * 2, TILE * 2), (0, 0, 0, 0))
    canvas.paste(tiles[0], (0, 0))
    canvas.paste(tiles[1], (TILE, 0))
    canvas.paste(tiles[2], (0, TILE))
    canvas.paste(tiles[3], (TILE, TILE))
    parent_img = canvas.resize((TILE, TILE), Image.LANCZOS)

    out = BytesIO()
    parent_img.save(out, format="PNG", optimize=True)
    data = out.getvalue()
    write_tile_file_map(map_id, z, x, y, data)

    # Update metadata
    bytes_hash = blake2s_hex(data)[:16]
    existing = get_tile_map(map_id, z, x, y)
    content_ver = (existing.contentVer or 0) + 1 if existing else 1
    h = hash_tile_payload(algorithmVersion=1, contentVer=content_ver, bytesHash=bytes_hash, seed="parent")
    upsert_tile_map(map_id, z, x, y, {"status": "READY", "hash": h, "contentVer": content_ver, "seed": "parent"})
    return data


def generate_all_parent_tiles_map(map_id: str, ZMAX: int) -> None:
    # For each level from ZMAX-1 down to 0, build parents if any children exist
    for z in range(ZMAX - 1, -1, -1):
        tiles_per_side = 1 << z
        for x in range(tiles_per_side):
            for y in range(tiles_per_side):
                bufs = [read_tile_file_map(map_id, z + 1, x * 2 + dx, y * 2 + dy) for dx in (0, 1) for dy in (0, 1)]
                if any(bufs):
                    generate_parent_tile_map(map_id, z, x, y)

# Backward-compat wrappers (default map)
def generate_parent_tile(z: int, x: int, y: int) -> Optional[bytes]:
    return generate_parent_tile_map("default", z, x, y)


def generate_all_parent_tiles(ZMAX: int) -> None:
    return generate_all_parent_tiles_map("default", ZMAX)

