from __future__ import annotations
import base64
import os
from io import BytesIO
from typing import List, Literal, Optional, Tuple
import time
import json

import httpx
from PIL import Image, ImageDraw
from pathlib import Path

from .coords import TILE, ZMAX, parent_of
from .storage import read_tile_file_map, write_tile_file_map
from .db import upsert_tile_map, update_tile_map, get_tile_map
from .hashing import blake2s_hex, hash_tile_payload
from .parent_tiles import generate_parent_tile_map

 

NeighborDir = Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"]


def _neighbors(map_id: str, z: int, x: int, y: int) -> List[Tuple[NeighborDir, Optional[bytes]]]:
    dirs: List[Tuple[NeighborDir, int, int]] = [
        ("N", 0, -1), ("S", 0, 1), ("E", 1, 0), ("W", -1, 0),
        ("NE", 1, -1), ("NW", -1, -1), ("SE", 1, 1), ("SW", -1, 1),
    ]
    out: List[Tuple[NeighborDir, Optional[bytes]]] = []
    for d, dx, dy in dirs:
        out.append((d, read_tile_file_map(map_id, z, x + dx, y + dy)))
    return out


def _checkerboard_background(size: int = TILE * 3, cell: int = 16) -> Image.Image:
    img = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(0, size, cell):
        for x in range(0, size, cell):
            if (x // cell + y // cell) % 2 == 0:
                draw.rectangle([x, y, x + cell, y + cell], fill=(230, 230, 230, 255))
    return img


def _compose_grid_with_neighbors(neis: List[Tuple[NeighborDir, Optional[bytes]]]) -> Image.Image:
    grid = _checkerboard_background()
    positions = {
        "NW": (0, 0), "N": (TILE, 0), "NE": (TILE * 2, 0),
        "W": (0, TILE),                "E": (TILE * 2, TILE),
        "SW": (0, TILE * 2), "S": (TILE, TILE * 2), "SE": (TILE * 2, TILE * 2),
    }
    for d, buf in neis:
        if buf and d in positions:
            with Image.open(BytesIO(buf)).convert("RGBA") as im:
                grid.paste(im.resize((TILE, TILE)), positions[d])
    return grid

def _debug_dirs() -> Tuple[Path, Path]:
    """Return (debug_dir, test_dir), creating them if needed."""
    root = Path(os.environ.get("INFINIMAP_ROOT") or Path(__file__).resolve().parents[1])
    debug_dir = root / ".debug"
    test_dir = root / "test"
    try:
        debug_dir.mkdir(parents=True, exist_ok=True)
        test_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return debug_dir, test_dir


def _full_prompt(style_name: str, user_prompt: str) -> str:
    # TS-style prompt: ask the model to complete the full 3x3 image coherently
    base = (
        "complete image. do not modify existing art's position or content.\n\n"
        f"Style: {style_name}\n"
    )
    extra = f"Additional context: {user_prompt.strip()}" if user_prompt and user_prompt.strip() else ""
    return base + extra


async def _fal_generate_edit(grid_png: bytes, prompt: str) -> Optional[bytes]:
    """Send the 3x3 grid to fal-ai using a public URL as required by the endpoint.
    We first upload the PNG to a temporary public host, then call the edit endpoint
    with image_urls = [public_url]. Falls back to alternative shapes if needed.
    """
    api_key = os.environ.get("FAL_API_KEY") or os.environ.get("FAL_KEY")
    if not api_key:
        print("[fal-edit] missing FAL_API_KEY", flush=True)
        return None
    url = "https://fal.run/fal-ai/nano-banana/edit"
    headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}

    b64 = base64.b64encode(grid_png).decode()

    async def _upload_public_image(buf: bytes) -> Optional[str]:
        # Anonymous temp host; replace with your own (S3/CDN) in production.
        try:
            async with httpx.AsyncClient(timeout=60) as up:
                files = {"file": ("grid.png", buf, "image/png")}
                up_resp = await up.post("https://0x0.st", files=files)
                if 200 <= up_resp.status_code < 300:
                    url_text = (await up_resp.aread()).decode(errors="ignore").strip()
                    if url_text.startswith("http"):
                        print(f"[upload] public grid url: {url_text}")
                        # Save url to test/ for diagnostics
                        try:
                            _, test_dir = _debug_dirs()
                            (test_dir / f"public-upload-url-{int(time.time())}.txt").write_text(url_text)
                        except Exception:
                            pass
                        return url_text
                print(f"[upload] failed status={up_resp.status_code} body={up_resp.text[:200]}")
                return None
        except Exception as e:
            print(f"[upload] exception: {e}")
            return None

    def parse_resp_json(obj: dict) -> Optional[bytes]:
        # Try several expected shapes
        if not isinstance(obj, dict):
            return None
        if obj.get("image") and isinstance(obj["image"], dict) and obj["image"].get("data"):
            return base64.b64decode(obj["image"]["data"])  # inline base64 image
        if obj.get("images") and isinstance(obj["images"], list) and obj["images"]:
            first = obj["images"][0]
            if isinstance(first, dict) and first.get("url"):
                return first["url"]  # return URL sentinel
        if obj.get("output") and isinstance(obj["output"], list) and obj["output"]:
            # Some APIs return an output array with URLs
            first = obj["output"][0]
            if isinstance(first, dict) and first.get("url"):
                return first["url"]
        return None

    public_url = await _upload_public_image(grid_png)
    if not public_url:
        print("[fal-edit] could not obtain public URL for grid image")
        return None

    attempts = [
        ("shape_urls", {"prompt": prompt, "image_urls": [public_url]}),
        # Fallback variants
        ("shape_url_single", {"prompt": prompt, "image_url": public_url}),
        ("shape_images_base64", {"prompt": prompt, "images": [{"data": b64, "mime_type": "image/png"}]}),
    ]

    async with httpx.AsyncClient(timeout=120) as client:
        for shape_name, payload in attempts:
            start = time.time()
            resp = await client.post(url, json=payload, headers=headers)
            elapsed_ms = int((time.time() - start) * 1000)
            ok = 200 <= resp.status_code < 300
            print(f"[fal-edit:{shape_name}] status={resp.status_code} elapsed={elapsed_ms}ms payloadKB={len(grid_png)//1024}")
            if not ok:
                # Save error body to test/ for diagnostics
                try:
                    _, test_dir = _debug_dirs()
                    (test_dir / f"fal-error-{shape_name}-{int(time.time())}.txt").write_text(
                        f"status={resp.status_code}\nbody=\n{resp.text[:2000]}\n")
                except Exception:
                    pass
                continue
            # Try to parse JSON
            ctype = resp.headers.get("content-type", "")
            body = await resp.aread()
            if "application/json" in ctype:
                try:
                    data = resp.json()
                except Exception:
                    data = None
                img_or_url = parse_resp_json(data) if isinstance(data, dict) else None
                if isinstance(img_or_url, (bytes, bytearray)):
                    return bytes(img_or_url)
                if isinstance(img_or_url, str):
                    try:
                        got = await client.get(img_or_url)
                        got.raise_for_status()
                        return got.content
                    except Exception as e:
                        print(f"[fal-edit:{shape_name}] failed to fetch url: {e}")
                        continue
            else:
                # Some endpoints return image bytes directly
                if body:
                    return body
        print("[fal-edit] all payload shapes failed")
        return None


 


def _stub_generate_center(prompt: str, seed_hex: str, neighbors: List[Tuple[NeighborDir, Optional[bytes]]]) -> bytes:
    # Deterministic colored tile with edge hints for neighbors
    r = int(seed_hex[0:2], 16)
    g = int(seed_hex[2:4], 16)
    b = (len(prompt) * 19) % 255
    img = Image.new("RGBA", (TILE, TILE), (r, g, b, 255))
    draw = ImageDraw.Draw(img)
    # Simple edge markers
    for d, buf in neighbors:
        if not buf:
            continue
        if d == "N":
            draw.line([(0, 0), (TILE, 0)], fill=(255, 255, 255, 255), width=1)
        if d == "S":
            draw.line([(0, TILE - 1), (TILE, TILE - 1)], fill=(255, 255, 255, 255), width=1)
        if d == "W":
            draw.line([(0, 0), (0, TILE)], fill=(255, 255, 255, 255), width=1)
        if d == "E":
            draw.line([(TILE - 1, 0), (TILE - 1, TILE)], fill=(255, 255, 255, 255), width=1)
    out = BytesIO()
    img.save(out, format="WEBP", quality=90)
    return out.getvalue()


async def generate_tile_preview(map_id: str, z: int, x: int, y: int, prompt: str) -> bytes:
    if z != ZMAX:
        raise ValueError("Generation only at max zoom")
    style_name = os.environ.get("STYLE_NAME", "default")
    seed_hex = blake2s_hex(f"{z}:{x}:{y}:{style_name}:{prompt}".encode())[:8]
    neis = _neighbors(map_id, z, x, y)
    grid = _compose_grid_with_neighbors(neis)
    # Build TS-style prompt and call the model with the full 3x3 context (no mask)
    buf = BytesIO()
    grid.save(buf, format="PNG")
    png_data = buf.getvalue()
    full_prompt = _full_prompt(style_name, prompt)

    # Debug: save grid to .debug and also to test/ as the exact uploaded image
    try:
        debug_dir, test_dir = _debug_dirs()
        (debug_dir / f"debug-grid-{seed_hex}.png").write_bytes(png_data)
        (test_dir / f"upload-preview-z{z}-x{x}-y{y}-{seed_hex}.png").write_bytes(png_data)
        # Save prompt snapshot
        (test_dir / f"upload-preview-z{z}-x{x}-y{y}-{seed_hex}.txt").write_text(
            json.dumps({
                "z": z, "x": x, "y": y,
                "style": style_name,
                "prompt": full_prompt,
                "neighborsWithContent": [d for d, b in neis if b is not None],
                "ts": time.time(),
            }, indent=2)
        )
    except Exception as e:
        print(f"[debug] failed to save preview upload artifacts: {e}")

    result = await _fal_generate_edit(png_data, full_prompt)
    if not result:
        # fallback: compose neighbors + stub in center as a 3×3 grid
        center = _stub_generate_center(prompt, seed_hex, neis)
        grid.paste(Image.open(BytesIO(center)).convert("RGBA").resize((TILE, TILE)), (TILE, TILE))
        out = BytesIO()
        grid.save(out, format="WEBP", quality=90)
        return out.getvalue()
    # Ensure 768×768 webp (resize if needed like TS), and save debug/test response
    with Image.open(BytesIO(result)).convert("RGBA") as im:
        try:
            debug_dir, test_dir = _debug_dirs()
            (debug_dir / f"debug-response-{seed_hex}.png").write_bytes(result)
            (test_dir / f"response-preview-z{z}-x{x}-y{y}-{seed_hex}.png").write_bytes(result)
        except Exception as e:
            print(f"[debug] failed to save preview response: {e}")
        if im.size != (TILE * 3, TILE * 3):
            im = im.resize((TILE * 3, TILE * 3))
        out = BytesIO()
        im.save(out, format="WEBP", quality=90)
        return out.getvalue()


async def generate_tile(map_id: str, z: int, x: int, y: int, prompt: str) -> dict:
    if z != ZMAX:
        raise ValueError("Generation only at max zoom")
    # Mark pending
    rec = upsert_tile_map(map_id, z, x, y, {"status": "PENDING"})
    style_name = os.environ.get("STYLE_NAME", "default")
    seed_hex = blake2s_hex(f"{z}:{x}:{y}:{style_name}:{prompt}".encode())[:8]
    neis = _neighbors(map_id, z, x, y)
    # Log neighbor diagnostics
    has_dirs = [d for d, b in neis if b is not None]
    print(f"[gen] z={z} x={x} y={y} neighbors={len(has_dirs)}/8 present: {has_dirs}")
    grid = _compose_grid_with_neighbors(neis)
    b = BytesIO()
    grid.save(b, format="PNG")
    png_grid = b.getvalue()
    # TS-style prompt over full 3x3 context
    full_prompt = _full_prompt(style_name, prompt)
    # Debug: save grid (uploaded image) and metadata to both .debug and test/
    try:
        debug_dir, test_dir = _debug_dirs()
        (debug_dir / f"debug-grid-{seed_hex}.png").write_bytes(png_grid)
        (test_dir / f"upload-z{z}-x{x}-y{y}-{seed_hex}.png").write_bytes(png_grid)
        (test_dir / f"upload-z{z}-x{x}-y{y}-{seed_hex}.txt").write_text(
            json.dumps({
                "z": z, "x": x, "y": y,
                "style": style_name,
                "prompt": full_prompt,
                "neighborsWithContent": has_dirs,
                "payloadKB": len(png_grid)//1024,
                "ts": time.time(),
            }, indent=2)
        )
    except Exception as e:
        print(f"[debug] failed to save upload artifacts: {e}")
    result = await _fal_generate_edit(png_grid, full_prompt)
    tile_bytes: bytes
    if result:
        with Image.open(BytesIO(result)).convert("RGBA") as im:
            # Debug: save raw response
            try:
                debug_dir, test_dir = _debug_dirs()
                (debug_dir / f"debug-response-{seed_hex}.png").write_bytes(result)
                (test_dir / f"response-z{z}-x{x}-y{y}-{seed_hex}.png").write_bytes(result)
            except Exception as e:
                print(f"[debug] failed to save response: {e}")
            grid_w, grid_h = im.size
            grid_size = TILE * 3
            if (grid_w, grid_h) != (grid_size, grid_size) and grid_w and grid_h:
                scale = grid_w / float(grid_size)
                left = int(TILE * scale)
                top = int(TILE * scale)
                width = int(TILE * scale)
                height = int(TILE * scale)
                print(f"[gen] non-std response {grid_w}x{grid_h}, scale={scale:.2f}, crop=({left},{top},{width},{height})")
                extract = im.crop((left, top, left + width, top + height))
            else:
                extract = im.crop((TILE, TILE, TILE * 2, TILE * 2))
            crop = extract.resize((TILE, TILE), Image.LANCZOS)
            outb = BytesIO()
            crop.save(outb, format="WEBP", quality=90)
            tile_bytes = outb.getvalue()
            try:
                # Save final center tile for debugging
                debug_dir, test_dir = _debug_dirs()
                (test_dir / f"center-z{z}-x{x}-y{y}-{seed_hex}.webp").write_bytes(tile_bytes)
            except Exception as e:
                print(f"[debug] failed to save center tile: {e}")
    else:
        # minimal fallback to keep pipeline alive if API fails
        tile_bytes = _stub_generate_center(prompt, seed_hex, neis)
        try:
            debug_dir, test_dir = _debug_dirs()
            (test_dir / f"center-stub-z{z}-x{x}-y{y}-{seed_hex}.webp").write_bytes(tile_bytes)
        except Exception as e:
            print(f"[debug] failed to save stub tile: {e}")

    # Persist: write center tile and also fill empty neighbors from the same 3x3 response
    updated_coords = []
    # Write center first
    write_tile_file_map(map_id, z, x, y, tile_bytes)
    bytes_hash = blake2s_hex(tile_bytes)[:16]
    content_ver = (rec.contentVer or 0) + 1
    h = hash_tile_payload(algorithmVersion=1, contentVer=content_ver, bytesHash=bytes_hash, seed=seed_hex)
    update_tile_map(map_id, z, x, y, {"status": "READY", "hash": h, "contentVer": content_ver, "seed": seed_hex})
    updated_coords.append((x, y))

    # Try to write neighbors if empty using the same result grid
    if result:
        try:
            with Image.open(BytesIO(result)).convert("RGBA") as imgrid:
                grid_w, grid_h = imgrid.size
                grid_size = TILE * 3
                scale = grid_w / float(grid_size) if grid_w and grid_h else 1.0
                for dy in range(3):
                    for dx in range(3):
                        tx, ty = x + dx - 1, y + dy - 1
                        if tx == x and ty == y:
                            continue
                        exists = read_tile_file_map(map_id, z, tx, ty)
                        if exists:
                            continue
                        # extract
                        if (grid_w, grid_h) != (grid_size, grid_size):
                            left = int(dx * TILE * scale)
                            top = int(dy * TILE * scale)
                            right = int((dx + 1) * TILE * scale)
                            bottom = int((dy + 1) * TILE * scale)
                            cell = imgrid.crop((left, top, right, bottom))
                        else:
                            cell = imgrid.crop((dx * TILE, dy * TILE, (dx + 1) * TILE, (dy + 1) * TILE))
                        cell = cell.resize((TILE, TILE), Image.LANCZOS)
                        outb = BytesIO()
                        cell.save(outb, format="WEBP", quality=90)
                        data = outb.getvalue()
                        write_tile_file_map(map_id, z, tx, ty, data)
                        # meta
                        t_hash = blake2s_hex(data)[:16]
                        t_rec = get_tile_map(map_id, z, tx, ty)
                        t_ver = (t_rec.contentVer or 0) + 1 if t_rec else 1
                        t_h = hash_tile_payload(algorithmVersion=1, contentVer=t_ver, bytesHash=t_hash, seed=seed_hex)
                        upsert_tile_map(map_id, z, tx, ty, {"status": "READY", "hash": t_h, "contentVer": t_ver, "seed": seed_hex})
                        updated_coords.append((tx, ty))
        except Exception as e:
            print(f"[gen] neighbor fill failed: {e}")

    # Generate parents up the chain for all updated coords
    level_z = z
    cur_level = set(updated_coords)
    while level_z > 0 and cur_level:
        parents = set()
        for (cx, cy) in cur_level:
            p = parent_of(level_z, cx, cy)
            generate_parent_tile_map(map_id, p["z"], p["x"], p["y"])
            parents.add((p["x"], p["y"]))
        cur_level = parents
        level_z -= 1

    # Return center record
    center_rec = get_tile_map(map_id, z, x, y)
    return {"hash": center_rec.hash if center_rec else h, "contentVer": center_rec.contentVer if center_rec else content_ver}

