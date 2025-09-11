PyApp — FastAPI version of Infinimap

Overview
- Minimal FastAPI app that replicates the tile workflow using fal.ai:
  - Neighbor‑aware generation (uses 3×3 context)
  - Text‑to‑image and Image‑to‑Image edit via configurable models:
    - Default: nano-banana (`fal-ai/nano-banana` and `/edit`)
    - Optional: fast-lightning SDXL (`fal-ai/fast-lightning-sdxl` and `/image-to-image`)
  - File‑based storage for tiles and metadata
  - Parent tile compositing (2×2 children → downscale)

Quick Start
1) Install deps:
   pip install -r requirements.txt
2) Configure .env (auto‑loaded at startup):
   - Set `FAL_API_KEY` and other basics (see `.env`).
   - To pick a model, uncomment EXACTLY one of:
     - `export USE_MODEL=banana` (default)
     - `export USE_MODEL=lightning`
3) Run (from the project root):
   uvicorn main:app --reload
4) Open:
   http://localhost:8000/py/map

Notes
- If fal.ai calls fail or no API key is present, the app falls back to a stub generator for tiles and previews.
- Uses only FastAPI + HTML/CSS/JS (Leaflet via CDN) on the frontend.

Model Selection (fal.ai)
- Switch models by uncommenting one line in `.env`:
  - `export USE_MODEL=banana` (nano‑banana; default if unset)
  - `export USE_MODEL=lightning` (fast‑lightning SDXL)
- Under the hood, the app also respects `FAL_PRESET` if set; `FAL_PRESET` overrides `USE_MODEL`.
- Endpoints used:
  - Banana: T2I `https://fal.run/fal-ai/nano-banana`, I2I `https://fal.run/fal-ai/nano-banana/edit`
  - Lightning: T2I `https://fal.run/fal-ai/fast-lightning-sdxl`, I2I `https://fal.run/fal-ai/fast-lightning-sdxl/image-to-image`

Interactions
- Right-click a tile to open actions:
  - Regenerate from surrounding (neighbors-only)
  - Generate from prompt (uses the prompt field)
  - Delete current tile
- Left-click only drags/pans the map; it does not trigger generation.
- Scroll wheel zoom: default is ~30% zoomed out from previous view; range is ~3× in/out from default.
- Select multiple tiles with Shift+Drag or the Select button, then:
  - Generate Selected (prompt) — enqueues all tiles with the prompt
  - Regen Selected (neighbors) — enqueues all tiles using neighbor blending
  - Delete Selected — removes tiles in the highlighted area
 - Toggle "Single Tile Only" in the panel:
   - When enabled, generation requests do not fill any neighbors; only the clicked/selected tiles are updated.
   - For edit previews (confirm-edit), the server updates only the center tile when `singleOnly` is true.

Pathing & Storage (WSL/Windows friendly)
- The app writes tiles, metadata, and previews into the project root by default:
  - .tiles/ (generated WEBP tiles)
  - .meta/ (JSON metadata per tile)
  - .temp/ (preview composites)
- Paths are anchored to the repository root derived from `lib/storage.py` (stable regardless of current working directory).
- Override the base output location by setting `INFINIMAP_ROOT` (absolute or relative path):
  - Example (Linux/WSL): `INFINIMAP_ROOT=/mnt/d/infinimap-output uvicorn main:app --reload`
  - Example (PowerShell via WSL `wsl.exe`): `$env:INFINIMAP_ROOT='D:\\infinimap-output'; wsl uvicorn main:app --reload`
- `DEFAULT_TILE_PATH` can be set to a custom placeholder tile; if missing, a gray tile is used.

WSL Tips
- Prefer running the server inside WSL (Ubuntu) and accessing via `http://localhost:8000/py/map` in Windows.
- If you want outputs on a Windows drive, set `INFINIMAP_ROOT` to a `/mnt/<drive>/...` path.
