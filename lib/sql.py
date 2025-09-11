import sqlite3
import os
from pathlib import Path
from datetime import datetime
from typing import Optional

# Determine DB location under INFINIMAP_ROOT or project root
_here = Path(__file__).resolve()
_root = Path(os.environ.get("INFINIMAP_ROOT", str(_here.parent.parent)))
DB_PATH = _root / "infinimap.db"


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=NORMAL;")
    cur.execute("PRAGMA foreign_keys=ON;")
    cur.close()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn)
    return conn


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cur = conn.execute(f"PRAGMA table_info({table});")
    cols = [row[1] for row in cur.fetchall()]
    return column in cols


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS maps (
              id TEXT PRIMARY KEY,
              title TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS tiles (
              map_id TEXT NOT NULL,
              z INTEGER NOT NULL,
              x INTEGER NOT NULL,
              y INTEGER NOT NULL,
              status TEXT NOT NULL,
              seed TEXT,
              hash TEXT,
              content_ver INTEGER,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (map_id, z, x, y),
              FOREIGN KEY (map_id) REFERENCES maps(id) ON DELETE CASCADE
            );
            """
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_tiles_map_z ON tiles(map_id, z);")
        c.execute("CREATE INDEX IF NOT EXISTS idx_tiles_updated ON tiles(updated_at);")
        # Migrate: add seq column if missing
        if not _has_column(conn, "maps", "seq"):
            c.execute("ALTER TABLE maps ADD COLUMN seq INTEGER NOT NULL DEFAULT 0;")

        # Ensure default map exists
        now = datetime.utcnow().isoformat() + "Z"
        c.execute(
            "INSERT OR IGNORE INTO maps(id, title, created_at, updated_at) VALUES (?,?,?,?)",
            ("default", "Default", now, now),
        )
        conn.commit()


def get_next_sequence(map_id: str) -> int:
    now = datetime.utcnow().isoformat() + "Z"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO maps(id, title, created_at, updated_at) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING",
            (map_id, None, now, now),
        )
        # Read current seq
        row = conn.execute("SELECT seq FROM maps WHERE id=?", (map_id,)).fetchone()
        cur = int(row["seq"]) if row and row["seq"] is not None else 0
        nxt = cur + 1
        conn.execute("UPDATE maps SET seq=?, updated_at=? WHERE id=?", (nxt, now, map_id))
        conn.commit()
        return nxt


def ensure_map(map_id: str, title: Optional[str] = None) -> None:
    if not map_id:
        map_id = "default"
    now = datetime.utcnow().isoformat() + "Z"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO maps(id, title, created_at, updated_at) VALUES(?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at, title=COALESCE(excluded.title, maps.title)",
            (map_id, title, now, now),
        )
        conn.commit()
