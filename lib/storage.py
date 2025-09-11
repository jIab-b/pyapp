import os
from pathlib import Path
from typing import Optional, List

from .coords import ZMAX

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
DOWNLOAD_BASE = ROOT / ".download"
UPLOAD_BASE = ROOT / ".upload"

def ensure_dirs():
    TILES_BASE.mkdir(parents=True, exist_ok=True)
    META_BASE.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    DOWNLOAD_BASE.mkdir(parents=True, exist_ok=True)
    UPLOAD_BASE.mkdir(parents=True, exist_ok=True)


def ensure_map_dirs(map_id: str = "default") -> None:
    """Ensure per-map directories exist."""
    ensure_dirs()
    (TILES_BASE / map_id).mkdir(parents=True, exist_ok=True)
    (META_BASE / map_id).mkdir(parents=True, exist_ok=True)
    (DOWNLOAD_BASE / map_id).mkdir(parents=True, exist_ok=True)
    (UPLOAD_BASE / map_id).mkdir(parents=True, exist_ok=True)


def list_maps() -> List[str]:
    """List available map IDs based on directories present under .tiles/ and .meta/."""
    ensure_dirs()
    tiles = {p.name for p in TILES_BASE.iterdir() if p.is_dir()}
    metas = {p.name for p in META_BASE.iterdir() if p.is_dir()}
    out = sorted(tiles.union(metas) or {"default"})
    return out

def tile_path_map(map_id: str, z: int, x: int, y: int) -> Path:
    """Return the canonical tile file path.
    For ZMAX, store as x_y.png. We do not persist non-ZMAX tiles anymore.
    """
    ensure_map_dirs(map_id)
    if z == ZMAX:
        return (TILES_BASE / map_id) / f"{x}_{y}.png"
    # Non-ZMAX tiles are not persisted; path only used for legacy reads.
    return (TILES_BASE / map_id) / f"{z}_{x}_{y}.png"


def tile_path(z: int, x: int, y: int) -> Path:
    """Backward-compatible path (default map)."""
    return tile_path_map("default", z, x, y)

def read_tile_file_map(map_id: str, z: int, x: int, y: int) -> Optional[bytes]:
    # Prefer new scheme for ZMAX (x_y.png). Fallback to legacy z_x_y.{png,webp} and x_y.webp.
    candidates: List[Path] = []
    if z == ZMAX:
        candidates.append((TILES_BASE / map_id) / f"{x}_{y}.png")
        candidates.append((TILES_BASE / map_id) / f"{z}_{x}_{y}.png")
        candidates.append((TILES_BASE / map_id) / f"{x}_{y}.webp")
        candidates.append((TILES_BASE / map_id) / f"{z}_{x}_{y}.webp")
    else:
        # Non-ZMAX: we no longer persist; allow legacy fallback lookup
        candidates.append((TILES_BASE / map_id) / f"{z}_{x}_{y}.png")
        candidates.append((TILES_BASE / map_id) / f"{z}_{x}_{y}.webp")
    for p in candidates:
        try:
            return p.read_bytes()
        except FileNotFoundError:
            continue
    return None

def read_tile_file(z: int, x: int, y: int) -> Optional[bytes]:
    return read_tile_file_map("default", z, x, y)


def write_tile_file_map(map_id: str, z: int, x: int, y: int, buf: bytes) -> None:
    # Only persist max-zoom tiles
    if z != ZMAX:
        return
    p = tile_path_map(map_id, z, x, y)
    p.write_bytes(buf)


def write_tile_file(z: int, x: int, y: int, buf: bytes) -> None:
    write_tile_file_map("default", z, x, y, buf)


def meta_path_map(map_id: str, z: int, x: int, y: int) -> Path:
    ensure_map_dirs(map_id)
    return (META_BASE / map_id) / f"{z}_{x}_{y}.json"


def download_dir_for_map(map_id: str) -> Path:
    """Return the directory to store uploaded/downloaded/final artifacts for a map."""
    ensure_map_dirs(map_id)
    return DOWNLOAD_BASE / map_id


def upload_dir_for_map(map_id: str) -> Path:
    """Return the directory to store uploaded composite images for a map."""
    ensure_map_dirs(map_id)
    return UPLOAD_BASE / map_id
