from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Optional, List, Dict

from .sql import get_conn, ensure_map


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
    with get_conn() as conn:
        row = conn.execute(
            "SELECT map_id, z, x, y, status, seed, hash, content_ver, created_at, updated_at FROM tiles WHERE map_id=? AND z=? AND x=? AND y=?",
            (map_id, z, x, y),
        ).fetchone()
        if not row:
            return None
        return TileRecord(
            z=row["z"], x=row["x"], y=row["y"], status=row["status"], seed=row["seed"], hash=row["hash"],
            contentVer=row["content_ver"], createdAt=row["created_at"], updatedAt=row["updated_at"],
        )


def upsert_tile_map(map_id: str, z: int, x: int, y: int, patch: Dict) -> TileRecord:
    ensure_map(map_id)
    cur = get_tile_map(map_id, z, x, y)
    base = TileRecord(z=z, x=x, y=y, status=(cur.status if cur else "EMPTY")) if cur else TileRecord(z, x, y, "EMPTY")
    merged = {**asdict(base), **patch}
    # Defaults and timestamps (be careful: setdefault won't override None)
    if merged.get("contentVer") is None:
        merged["contentVer"] = (cur.contentVer if cur else 1)
    if not merged.get("createdAt"):
        merged["createdAt"] = (cur.createdAt if cur and cur.createdAt else now_iso())
    merged["updatedAt"] = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tiles(map_id, z, x, y, status, seed, hash, content_ver, created_at, updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(map_id,z,x,y) DO UPDATE SET
              status=excluded.status,
              seed=COALESCE(excluded.seed, tiles.seed),
              hash=COALESCE(excluded.hash, tiles.hash),
              content_ver=COALESCE(excluded.content_ver, tiles.content_ver),
              updated_at=excluded.updated_at
            """,
            (
                map_id, z, x, y,
                merged.get("status", "EMPTY"),
                merged.get("seed"),
                merged.get("hash"),
                merged.get("contentVer"),
                merged.get("createdAt"),
                merged.get("updatedAt"),
            ),
        )
        conn.commit()
    return TileRecord(**merged)


def update_tile_map(map_id: str, z: int, x: int, y: int, patch: Dict) -> TileRecord:
    ensure_map(map_id)
    cur = get_tile_map(map_id, z, x, y) or TileRecord(z=z, x=x, y=y, status="EMPTY", contentVer=0, createdAt=now_iso())
    merged = {**asdict(cur), **patch}
    if not merged.get("createdAt"):
        merged["createdAt"] = cur.createdAt or now_iso()
    merged["updatedAt"] = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tiles(map_id, z, x, y, status, seed, hash, content_ver, created_at, updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(map_id,z,x,y) DO UPDATE SET
              status=excluded.status,
              seed=COALESCE(excluded.seed, tiles.seed),
              hash=COALESCE(excluded.hash, tiles.hash),
              content_ver=COALESCE(excluded.content_ver, tiles.content_ver),
              updated_at=excluded.updated_at
            """,
            (
                map_id, z, x, y,
                merged.get("status", "EMPTY"),
                merged.get("seed"),
                merged.get("hash"),
                merged.get("contentVer"),
                merged.get("createdAt"),
                merged.get("updatedAt"),
            ),
        )
        conn.commit()
    return TileRecord(**merged)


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

