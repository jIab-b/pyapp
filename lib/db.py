from __future__ import annotations
import json
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict

from .storage import meta_path_map


def meta_path(z: int, x: int, y: int) -> Path:
    """Backward-compatible default map meta path."""
    return meta_path_map("default", z, x, y)


@dataclass
class TileRecord:
    z: int
    x: int
    y: int
    status: str  # "EMPTY" | "PENDING" | "READY"
    seed: Optional[str] = None
    hash: Optional[str] = None
    contentVer: Optional[int] = None
    updatedAt: Optional[str] = None
    createdAt: Optional[str] = None


def now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def get_tile_map(map_id: str, z: int, x: int, y: int) -> Optional[TileRecord]:
    p = meta_path_map(map_id, z, x, y)
    try:
        data = json.loads(p.read_text())
        return TileRecord(**data)
    except FileNotFoundError:
        return None


def upsert_tile_map(map_id: str, z: int, x: int, y: int, patch: Dict) -> TileRecord:
    cur = get_tile_map(map_id, z, x, y)
    base = TileRecord(z=z, x=x, y=y, status=(cur.status if cur else "EMPTY")) if cur else TileRecord(z, x, y, "EMPTY")
    merged = {**asdict(base), **patch}
    # Defaults and timestamps
    merged.setdefault("contentVer", (cur.contentVer if cur else 1))
    merged.setdefault("createdAt", (cur.createdAt if cur else now_iso()))
    merged["updatedAt"] = now_iso()
    rec = TileRecord(**merged)
    meta_path_map(map_id, z, x, y).write_text(json.dumps(asdict(rec)))
    return rec


def update_tile_map(map_id: str, z: int, x: int, y: int, patch: Dict) -> TileRecord:
    cur = get_tile_map(map_id, z, x, y)
    if not cur:
        cur = TileRecord(z=z, x=x, y=y, status="EMPTY")
    merged = {**asdict(cur), **patch}
    merged.setdefault("createdAt", cur.createdAt or now_iso())
    merged["updatedAt"] = now_iso()
    rec = TileRecord(**merged)
    meta_path_map(map_id, z, x, y).write_text(json.dumps(asdict(rec)))
    return rec


def get_tiles_map(map_id: str, batch: List[Dict]) -> List[TileRecord]:
    out: List[TileRecord] = []
    for b in batch:
        t = get_tile_map(map_id, b["z"], b["x"], b["y"]) or TileRecord(z=b["z"], x=b["x"], y=b["y"], status="EMPTY")
        out.append(t)
    return out


# Backward-compat wrappers (default map)
def get_tile(z: int, x: int, y: int) -> Optional[TileRecord]:
    return get_tile_map("default", z, x, y)


def upsert_tile(z: int, x: int, y: int, patch: Dict) -> TileRecord:
    return upsert_tile_map("default", z, x, y, patch)


def update_tile(z: int, x: int, y: int, patch: Dict) -> TileRecord:
    return update_tile_map("default", z, x, y, patch)


def get_tiles(batch: List[Dict]) -> List[TileRecord]:
    return get_tiles_map("default", batch)

