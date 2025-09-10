from typing import TypedDict, Optional


class JobPayload(TypedDict):
    z: int
    x: int
    y: int
    prompt: str
    map: Optional[str]

