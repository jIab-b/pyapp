from typing import TypedDict, Optional


class JobPayload(TypedDict, total=False):
    z: int
    x: int
    y: int
    prompt: str
    map: Optional[str]
    singleOnly: bool
