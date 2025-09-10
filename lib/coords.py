import os

TILE = int(os.environ.get("TILE_SIZE", 256))
ZMAX = int(os.environ.get("ZMAX", 8))

def parent_of(z: int, x: int, y: int):
    return {"z": z - 1, "x": x // 2, "y": y // 2}

def children_of(z: int, x: int, y: int):
    zc = z + 1
    return [
        {"z": zc, "x": x * 2,     "y": y * 2},
        {"z": zc, "x": x * 2 + 1, "y": y * 2},
        {"z": zc, "x": x * 2,     "y": y * 2 + 1},
        {"z": zc, "x": x * 2 + 1, "y": y * 2 + 1},
    ]

