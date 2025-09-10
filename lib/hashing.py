import hashlib
from typing import List, Optional

from .db import get_tiles, upsert_tile
from .coords import parent_of


def blake2s_hex(data: bytes) -> str:
    h = hashlib.blake2s()
    h.update(data)
    return h.hexdigest()


def hash_tile_payload(
    *, algorithmVersion: int, contentVer: int, bytesHash: str, seed: Optional[str] = None, childHashes: Optional[List[str]] = None
) -> str:
    import json
    payload = {
        "algorithmVersion": algorithmVersion,
        "contentVer": contentVer,
        "bytesHash": bytesHash,
        "seed": seed,
        "childHashes": childHashes or [],
    }
    s = json.dumps(payload, separators=(",", ":"))
    return blake2s_hex(s.encode()).strip()[:16]


def bubble_hashes(z: int, x: int, y: int) -> None:
    cur = {"z": z, "x": x, "y": y}
    while cur["z"] > 0:
        p = parent_of(cur["z"], cur["x"], cur["y"])
        kids = [
            {"z": p["z"] + 1, "x": p["x"] * 2,     "y": p["y"] * 2},
            {"z": p["z"] + 1, "x": p["x"] * 2 + 1, "y": p["y"] * 2},
            {"z": p["z"] + 1, "x": p["x"] * 2,     "y": p["y"] * 2 + 1},
            {"z": p["z"] + 1, "x": p["x"] * 2 + 1, "y": p["y"] * 2 + 1},
        ]
        tiles = get_tiles(kids)
        child_hashes = [t.hash or "EMPTY" for t in tiles]
        bytes_hash = "PARENT"
        new_hash = hash_tile_payload(algorithmVersion=1, contentVer=1, bytesHash=bytes_hash, childHashes=child_hashes)
        any_ready = any(t.status == "READY" for t in tiles)
        upsert_tile(p["z"], p["x"], p["y"], {"status": "READY" if any_ready else "EMPTY", "hash": new_hash})
        cur = p

