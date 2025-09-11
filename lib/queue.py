import asyncio
from typing import Dict, Tuple

from .libtypes import JobPayload
from .generator import generate_tile


RUNNING: set[str] = set()


async def enqueue(payload: JobPayload) -> None:
    map_id = payload.get("map") or "default"
    key = f"{map_id}:{payload['z']}/{payload['x']}/{payload['y']}"
    if key in RUNNING:
        return
    RUNNING.add(key)
    try:
        await generate_tile(
            map_id,
            payload["z"],
            payload["x"],
            payload["y"],
            payload["prompt"],
            bool(payload.get("singleOnly", False)),
        )
    finally:
        RUNNING.discard(key)
