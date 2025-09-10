import os
from pathlib import Path
from typing import Optional, List

# Resolve a stable project root independent of the current working directory.
#
# Prefer an explicit override via the INFINIMAP_ROOT environment variable.
# Otherwise, default to the repository/app root inferred from this file's location:
#   lib/storage.py -> project_root/lib/storage.py, so parent.parent is the root.
_here = Path(__file__).resolve()
_default_root = _here.parent.parent
ROOT = Path(os.environ.get("INFINIMAP_ROOT", str(_default_root)))

# Base dirs
TILES_BASE = ROOT / ".tiles"
META_BASE = ROOT / ".meta"
TEMP_DIR = ROOT / ".temp"

def ensure_dirs():
    TILES_BASE.mkdir(parents=True, exist_ok=True)
    META_BASE.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)


def ensure_map_dirs(map_id: str = "default") -> None:
    """Ensure per-map directories exist."""
    ensure_dirs()
    (TILES_BASE / map_id).mkdir(parents=True, exist_ok=True)
    (META_BASE / map_id).mkdir(parents=True, exist_ok=True)


def list_maps() -> List[str]:
    """List available map IDs based on directories present under .tiles/ and .meta/."""
    ensure_dirs()
    tiles = {p.name for p in TILES_BASE.iterdir() if p.is_dir()}
    metas = {p.name for p in META_BASE.iterdir() if p.is_dir()}
    out = sorted(tiles.union(metas) or {"default"})
    return out

def tile_path_map(map_id: str, z: int, x: int, y: int) -> Path:
    ensure_map_dirs(map_id)
    return (TILES_BASE / map_id) / f"{z}_{x}_{y}.webp"


def tile_path(z: int, x: int, y: int) -> Path:
    """Backward-compatible path (default map)."""
    return tile_path_map("default", z, x, y)

def read_tile_file_map(map_id: str, z: int, x: int, y: int) -> Optional[bytes]:
    p = tile_path_map(map_id, z, x, y)
    try:
        return p.read_bytes()
    except FileNotFoundError:
        return None

def read_tile_file(z: int, x: int, y: int) -> Optional[bytes]:
    return read_tile_file_map("default", z, x, y)


def write_tile_file_map(map_id: str, z: int, x: int, y: int, buf: bytes) -> None:
    p = tile_path_map(map_id, z, x, y)
    p.write_bytes(buf)


def write_tile_file(z: int, x: int, y: int, buf: bytes) -> None:
    write_tile_file_map("default", z, x, y, buf)


def meta_path_map(map_id: str, z: int, x: int, y: int) -> Path:
    ensure_map_dirs(map_id)
    return (META_BASE / map_id) / f"{z}_{x}_{y}.json"
