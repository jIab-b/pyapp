PyApp — FastAPI version of Infinimap

Overview
- Minimal FastAPI app that replicates the tile workflow using fal.ai:
  - Neighbor‑aware generation (uses 3×3 context)
  - Text‑to‑image (fal-ai/nano-banana) and Image‑to‑Image edit (fal-ai/nano-banana/edit)
  - File‑based storage for tiles and metadata
  - Parent tile compositing (2×2 children → downscale)

Quick Start
1) Install deps:
   pip install -r requirements.txt
2) Set env:
   - ZMAX=8, TILE_SIZE=256
   - DEFAULT_TILE_PATH=./public/default-tile.webp
   - FAL_API_KEY=your_fal_key
3) Run (from the project root):
   uvicorn main:app --reload
4) Open:
   http://localhost:8000/py/map

Notes
- If fal.ai calls fail or no API key is present, the app falls back to a stub generator for tiles and previews.
- Uses only FastAPI + HTML/CSS/JS (Leaflet via CDN) on the frontend.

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
