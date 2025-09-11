import os
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, BackgroundTasks, HTTPException, Request
from fastapi.responses import Response, HTMLResponse, JSONResponse, RedirectResponse
from PIL import Image, ImageDraw

from lib.coords import TILE, ZMAX, parent_of, children_of
from lib.storage import (
    ensure_dirs,
    ensure_map_dirs,
    list_maps,
    read_tile_file_map,
    write_tile_file_map,
    tile_path_map,
    TEMP_DIR,
)
from lib.db import get_tile_map, upsert_tile_map, update_tile_map
from lib.hashing import blake2s_hex
from lib.generator import generate_tile, generate_tile_preview
from lib.parent_tiles import generate_parent_tile_map, generate_all_parent_tiles_map
from lib.queue import enqueue
from lib.sql import init_db, ensure_map


# Best-effort .env autoload: supports lines like `export KEY=value` or `KEY=value`.
def _autoload_dotenv():
    try:
        root = Path(__file__).resolve().parent
        env_path = root / ".env"
        if not env_path.exists():
            return
        for raw in env_path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            # Do not override already-set environment variables
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        # Non-fatal if .env cannot be parsed; continue with process env
        pass


# Load environment variables early
_autoload_dotenv()

# Default tile path: allow env override, else resolve relative to the project root.
# main.py is at project_root/main.py, so parent is the root.
DEFAULT_TILE_PATH = os.environ.get("DEFAULT_TILE_PATH") or str((Path(__file__).resolve().parent / "public" / "default-tile.webp"))

# Initialize DB
init_db()

app = FastAPI(title="Infinimap FastAPI")


@app.get("/py/map", response_class=HTMLResponse)
def map_page():
    tpl = (Path(__file__).parent / "frontend" / "index.html").read_text()
    return HTMLResponse(tpl)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/py/map")


@app.get("/py/api/maps")
def list_maps_api():
    return {"maps": list_maps()}


@app.post("/py/api/maps")
async def create_map_api(req: Request):
    body = await req.json()
    map_id = (body or {}).get("id", "").strip() or "default"
    if any(ch in map_id for ch in "/\\:*"):
        raise HTTPException(status_code=400, detail="Invalid map id")
    ensure_map_dirs(map_id)
    ensure_map(map_id)
    return {"ok": True, "id": map_id, "maps": list_maps()}


@app.get("/py/api/tiles/{map_id}/{z}/{x}/{y}")
def get_tile_image_map(map_id: str, z: int, x: int, y: int):
    ensure_dirs()
    ensure_map_dirs(map_id)
    body = read_tile_file_map(map_id, z, x, y)
    if not body:
        try:
            # Build an EMPTY tile with a black 1px boundary. If DEFAULT_TILE_PATH exists, use it as base.
            p = Path(DEFAULT_TILE_PATH)
            if p.exists():
                with Image.open(p).convert("RGBA") as base:
                    im = base.resize((TILE, TILE))
            else:
                im = Image.new("RGBA", (TILE, TILE), (230, 230, 230, 255))
            draw = ImageDraw.Draw(im)
            draw.rectangle([0, 0, TILE - 1, TILE - 1], outline=(0, 0, 0, 255), width=1)
            out = BytesIO()
            im.save(out, format="PNG", optimize=True)
            body = out.getvalue()
        except Exception:
            # very last resort
            img = Image.new("RGBA", (TILE, TILE), (230, 230, 230, 255))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 0, TILE - 1, TILE - 1], outline=(0, 0, 0, 255), width=1)
            out = BytesIO()
            img.save(out, format="PNG", optimize=True)
            body = out.getvalue()
    etag = '"' + blake2s_hex(body)[:16] + '"'
    headers = {
        "Content-Type": "image/png",
        "Cache-Control": "public, max-age=31536000, immutable",
        "ETag": etag,
    }
    return Response(content=body, media_type="image/png", headers=headers)


# Backward-compat: default map
@app.get("/py/api/tiles/{z}/{x}/{y}")
def get_tile_image(z: int, x: int, y: int):
    return get_tile_image_map("default", z, x, y)


@app.get("/py/api/meta/{map_id}/{z}/{x}/{y}")
def get_meta_map(map_id: str, z: int, x: int, y: int):
    t = get_tile_map(map_id, z, x, y)
    return JSONResponse({
        "status": t.status if t else "EMPTY",
        "hash": t.hash if t else "EMPTY",
        "updatedAt": t.updatedAt if t else None,
    })


# Backward-compat: default map
@app.get("/py/api/meta/{z}/{x}/{y}")
def get_meta(z: int, x: int, y: int):
    return get_meta_map("default", z, x, y)


@app.post("/py/api/claim/{map_id}/{z}/{x}/{y}")
async def claim_tile_map(map_id: str, z: int, x: int, y: int, req: Request, background: BackgroundTasks):
    if z != ZMAX:
        raise HTTPException(status_code=400, detail="Only max zoom can be claimed")
    body = await req.json()
    raw_prompt = (body or {}).get("prompt", "").strip()
    single_only = bool((body or {}).get("singleOnly", False))

    # Determine tile and neighbor existence via files (source of truth for content)
    from lib.storage import read_tile_file_map as _read_tile_file_map
    cur_exists = bool(_read_tile_file_map(map_id, z, x, y))
    has_neighbor = any(bool(_read_tile_file_map(map_id, z, x + dx, y + dy)) for dx, dy in ((0,-1),(0,1),(1,0),(-1,0)))

    # If tile is empty AND has no neighbors → require user prompt
    if not cur_exists and not has_neighbor and not raw_prompt:
        return JSONResponse({"error": "PROMPT_REQUIRED_EMPTY", "message": "Prompt required for isolated tile"}, status_code=400)

    # Normalize/construct prompt
    if raw_prompt:
        prompt = "a cartoonish, stylized pixel art art style, " + raw_prompt
    else:
        # Auto mode (tile exists or neighbors present): allow empty user prompt; provide a default style intention
        prompt = "a cartoonish, stylized pixel art art style, seamless continuation"

    existing = get_tile_map(map_id, z, x, y)
    if existing and existing.status == "PENDING":
        return {"ok": True, "status": "ALREADY_PENDING"}

    upsert_tile_map(map_id, z, x, y, {"status": "PENDING"})
    background.add_task(enqueue, {"map": map_id, "z": z, "x": x, "y": y, "prompt": prompt, "singleOnly": single_only})
    return {"ok": True, "status": "ENQUEUED"}


# Backward-compat: default map
@app.post("/py/api/claim/{z}/{x}/{y}")
async def claim_tile(z: int, x: int, y: int, req: Request, background: BackgroundTasks):
    return await claim_tile_map("default", z, x, y, req, background)

@app.post("/py/api/invalidate/{map_id}/{z}/{x}/{y}")
async def invalidate_tile_map(map_id: str, z: int, x: int, y: int, req: Request, background: BackgroundTasks):
    body = await req.json()
    prompt = (body or {}).get("prompt", "").strip()
    if prompt:
        prompt = "a cartoonish, stylized pixel art art style, " + prompt
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt is required")
    t = get_tile_map(map_id, z, x, y)
    if not t:
        raise HTTPException(status_code=404, detail="Tile not found")
    update_tile_map(map_id, z, x, y, {"status": "PENDING", "contentVer": (t.contentVer or 0) + 1})
    background.add_task(enqueue, {"map": map_id, "z": z, "x": x, "y": y, "prompt": prompt})
    return {"ok": True}


# Backward-compat: default map
@app.post("/py/api/invalidate/{z}/{x}/{y}")
async def invalidate_tile(z: int, x: int, y: int, req: Request, background: BackgroundTasks):
    return await invalidate_tile_map("default", z, x, y, req, background)

@app.delete("/py/api/delete/{map_id}/{z}/{x}/{y}")
async def delete_tile_map(map_id: str, z: int, x: int, y: int):
    if z != ZMAX:
        raise HTTPException(status_code=400, detail="Only max zoom tiles can be deleted")
    p = tile_path_map(map_id, z, x, y)
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    update_tile_map(map_id, z, x, y, {"status": "EMPTY", "hash": None, "contentVer": 0})

    # regenerate parents upward
    try:
        cz, cx, cy = z, x, y
        while cz > 0:
            parent = parent_of(cz, cx, cy)
            # If any children exist, rebuild; else clear parent
            kids = children_of(parent["z"], parent["x"], parent["y"])
            has_any = any(read_tile_file_map(map_id, kid["z"], kid["x"], kid["y"]) for kid in kids)
            if has_any:
                generate_parent_tile_map(map_id, parent["z"], parent["x"], parent["y"])
            else:
                tile_path_map(map_id, parent["z"], parent["x"], parent["y"]).unlink(missing_ok=True)
                update_tile_map(map_id, parent["z"], parent["x"], parent["y"], {"status": "EMPTY", "hash": None, "contentVer": 0})
            cz, cx, cy = parent["z"], parent["x"], parent["y"]
    except Exception:
        pass
    return {"ok": True}


@app.post("/py/api/edit-tile/{map_id}/{z}/{x}/{y}")
async def edit_tile_map(map_id: str, z: int, x: int, y: int, req: Request):
    body = await req.json()
    prompt = (body or {}).get("prompt", "").strip()
    if prompt:
        prompt = "a cartoonish, stylized pixel art art style, " + prompt
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt is required")

    composite = await generate_tile_preview(map_id, z, x, y, prompt)
    preview_id = f"preview-{map_id}-{z}-{x}-{y}-{int(datetime.utcnow().timestamp()*1000)}"
    (TEMP_DIR / f"{preview_id}.webp").write_bytes(composite)
    return {"previewUrl": f"/py/api/preview/{preview_id}", "previewId": preview_id}


# Backward-compat: default map
@app.post("/py/api/edit-tile/{z}/{x}/{y}")
async def edit_tile(z: int, x: int, y: int, req: Request):
    return await edit_tile_map("default", z, x, y, req)

def _circular_mask(size: int) -> Image.Image:
    # 3×3 radial mask, center opaque, edges feathered
    from math import sqrt
    img = Image.new("L", (size, size), 0)
    px = img.load()
    center = size / 2
    radius = size / 2
    for y in range(size):
        for x in range(size):
            dx, dy = x - center, y - center
            d = (dx*dx + dy*dy) ** 0.5
            if d <= radius * 0.5:
                a = 255
            elif d >= radius:
                a = 0
            else:
                a = int(255 * (1 - (d - radius * 0.5) / (radius * 0.5)))
            px[x, y] = a
    return img


@app.get("/py/api/preview/{id}")
def get_preview(id: str, mode: Optional[str] = None):
    # Raw or blended preview
    if not id.startswith("preview-"):
        raise HTTPException(status_code=400, detail="Invalid preview id")
    p = TEMP_DIR / f"{id}.webp"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Preview not found")
    raw = p.read_bytes()

    if mode != "blended":
        return Response(content=raw, media_type="image/webp", headers={"Cache-Control": "private, max-age=60"})

    # id can be: preview-{z}-{x}-{y}-{ts} (legacy) or preview-{map}-{z}-{x}-{y}-{ts}
    parts = id.split('-')
    if len(parts) < 5:
        return Response(content=raw, media_type="image/webp")
    if parts[0] != "preview":
        return Response(content=raw, media_type="image/webp")
    # Determine map id and coordinates robustly: take last 4 items as z,x,y,ts
    try:
        z = int(parts[-4]); cx = int(parts[-3]); cy = int(parts[-2])
    except Exception:
        return Response(content=raw, media_type="image/webp")
    map_id = "default" if len(parts) == 5 else "-".join(parts[1:-4])

    with Image.open(BytesIO(raw)).convert("RGBA") as im:
        if im.size != (TILE * 3, TILE * 3):
            im = im.resize((TILE * 3, TILE * 3))
        mask3 = _circular_mask(TILE * 3)
        out_tiles = []
        for dy in range(3):
            row = []
            for dx in range(3):
                tileX, tileY = cx + dx - 1, cy + dy - 1
                existing = read_tile_file_map(map_id, z, tileX, tileY)
                raw_tile = im.crop((dx*TILE, dy*TILE, (dx+1)*TILE, (dy+1)*TILE))
                if existing:
                    with Image.open(BytesIO(existing)).convert("RGBA") as bg:
                        bg = bg.resize((TILE, TILE))
                        tile_mask = mask3.crop((dx*TILE, dy*TILE, (dx+1)*TILE, (dy+1)*TILE))
                        comp = bg.copy()
                        comp.paste(raw_tile, (0,0), tile_mask)
                        row.append(comp)
                else:
                    row.append(raw_tile)
            out_tiles.append(row)
        canvas = Image.new("RGBA", (TILE*3, TILE*3), (0,0,0,0))
        for yy in range(3):
            for xx in range(3):
                canvas.paste(out_tiles[yy][xx], (xx*TILE, yy*TILE))
        outb = BytesIO()
        canvas.save(outb, format="WEBP", quality=90)
        return Response(content=outb.getvalue(), media_type="image/webp", headers={"Cache-Control": "private, max-age=60"})


@app.post("/py/api/confirm-edit/{map_id}/{z}/{x}/{y}")
async def confirm_edit_map(map_id: str, z: int, x: int, y: int, req: Request):
    body = await req.json()
    preview_url = body.get("previewUrl")
    selected_positions = body.get("selectedPositions") or []
    single_only = bool(body.get("singleOnly") or body.get("applyCenterOnly"))
    if not preview_url or not isinstance(selected_positions, list):
        raise HTTPException(status_code=400, detail="Invalid request")
    # Extract preview id
    import re
    m = re.search(r"/py/api/preview/(preview-[A-Za-z0-9_\-]+)", preview_url)
    if not m:
        raise HTTPException(status_code=400, detail="Invalid preview URL")
    preview_id = m.group(1)
    p = TEMP_DIR / f"{preview_id}.webp"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Preview not found")

    raw = p.read_bytes()
    # Prepare a set of selected coords
    selected = {(int(pos["x"]), int(pos["y"])) for pos in selected_positions if "x" in pos and "y" in pos}
    # If single_only mode, constrain updates strictly to the center tile
    if single_only:
        selected = {(x, y)}

    with Image.open(BytesIO(raw)).convert("RGBA") as im:
        if im.size != (TILE * 3, TILE * 3):
            im = im.resize((TILE * 3, TILE * 3))
        mask3 = _circular_mask(TILE * 3)
        updated = []
        for dy in range(3):
            for dx in range(3):
                tileX, tileY = x + dx - 1, y + dy - 1
                if selected and (tileX, tileY) not in selected:
                    continue
                gen_tile = im.crop((dx*TILE, dy*TILE, (dx+1)*TILE, (dy+1)*TILE))
                existing = read_tile_file_map(map_id, z, tileX, tileY)
                if existing:
                    with Image.open(BytesIO(existing)).convert("RGBA") as bg:
                        bg = bg.resize((TILE, TILE))
                        tile_mask = mask3.crop((dx*TILE, dy*TILE, (dx+1)*TILE, (dy+1)*TILE))
                        comp = bg.copy()
                        comp.paste(gen_tile, (0,0), tile_mask)
                        outb = BytesIO()
                        comp.save(outb, format="PNG", optimize=True)
                        write_tile_file_map(map_id, z, tileX, tileY, outb.getvalue())
                else:
                    outb = BytesIO()
                    gen_tile.save(outb, format="PNG", optimize=True)
                    write_tile_file_map(map_id, z, tileX, tileY, outb.getvalue())
                updated.append((tileX, tileY))

        # Bubble parents from lowest level up
        level_z = z
        cur_level = set(updated)
        while level_z > 0 and cur_level:
            parents = set()
            for (cx, cy) in cur_level:
                p = parent_of(level_z, cx, cy)
                parents.add((p["x"], p["y"]))
            for (px, py) in parents:
                generate_parent_tile_map(map_id, level_z - 1, px, py)
            cur_level = parents
            level_z -= 1

    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    return {"success": True}


# Backward-compat: default map
@app.post("/py/api/confirm-edit/{z}/{x}/{y}")
async def confirm_edit(z: int, x: int, y: int, req: Request):
    return await confirm_edit_map("default", z, x, y, req)


@app.post("/py/api/generate-parents/{map_id}")
def regen_parents_map(map_id: str):
    generate_all_parent_tiles_map(map_id, ZMAX)
    return {"ok": True}


# Backward-compat: default map
@app.post("/py/api/generate-parents")
def regen_parents():
    return regen_parents_map("default")
