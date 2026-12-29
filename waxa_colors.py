"""CIELAB Top-5 dominant color extraction, SQLite indexing, and ΔE search.

Stores per-content dominant colors in ``waxa_asset_flags.db`` (``asset_colors``)
so color filtering with an Eagle-style HSV picker + accuracy slider runs in
milliseconds over 60k+ assets with zero LLM/GPU cost.
"""

from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

try:
    from .waxa_sqlite import connect_readonly as _connect_ro
    from .waxa_sqlite import sqlite_file_uri as _sqlite_uri
except ImportError:  # standalone top-level import
    from waxa_sqlite import connect_readonly as _connect_ro  # type: ignore
    from waxa_sqlite import sqlite_file_uri as _sqlite_uri  # type: ignore


_COLOR_LOCK = threading.Lock()
_COLOR_STATE: dict[str, Any] = {
    "state": "idle",
    "scanned": 0,
    "indexed": 0,
    "total": 0,
    "started_at": None,
    "finished_at": None,
    "error": None,
}
_COLOR_BUILDING: set[str] = set()


def hex_to_rgb(hex_color: str) -> tuple[int, int, int] | None:
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def rgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert sRGB (0..255) to CIE L*a*b* (D65 illuminant)."""
    def _lin(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    rl, gl, bl = _lin(float(r)), _lin(float(g)), _lin(float(b))
    # sRGB -> XYZ (D65)
    x = (rl * 0.4124564 + gl * 0.3575761 + bl * 0.1804375) / 0.95047
    y = (rl * 0.2126729 + gl * 0.7151522 + bl * 0.0721750) / 1.00000
    z = (rl * 0.0193339 + gl * 0.1191920 + bl * 0.9503041) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    l_val = 116.0 * fy - 16.0
    a_val = 500.0 * (fx - fy)
    b_val = 200.0 * (fy - fz)
    return l_val, a_val, b_val


def accuracy_to_delta_e(accuracy: float) -> float:
    """Map UI accuracy slider (0..100) to CIELAB ΔE threshold (52..8)."""
    acc = max(0.0, min(100.0, float(accuracy)))
    return 52.0 - (acc / 100.0) * 44.0


def ensure_color_schema(con: sqlite3.Connection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS asset_colors (
            content_id TEXT NOT NULL,
            rank INTEGER NOT NULL,
            hex TEXT NOT NULL,
            l REAL NOT NULL,
            a REAL NOT NULL,
            b REAL NOT NULL,
            chroma REAL NOT NULL,
            ratio REAL NOT NULL,
            mtime_ns INTEGER,
            PRIMARY KEY (content_id, rank)
        )
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS ix_asset_colors_lab "
        "ON asset_colors (l, a, b)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS ix_asset_colors_chroma "
        "ON asset_colors (chroma, l)"
    )


def extract_dominant_colors(
    image_path: str,
    *,
    max_colors: int = 5,
) -> list[tuple[int, str, float, float, float, float, float]]:
    """Extract top-N dominant colors as (rank, hex, L, a, b, chroma, ratio)."""
    if not image_path or not os.path.isfile(image_path):
        return []
    try:
        from PIL import Image
    except ImportError:
        return []

    try:
        with Image.open(image_path) as im:
            im.draft("RGB", (64, 64))
            small = im.convert("RGB").resize((48, 48), Image.Resampling.BILINEAR)
            quant = small.quantize(colors=8, method=Image.Quantize.FASTOCTREE)
            palette = quant.getpalette() or []
            counts = quant.getcolors(maxcolors=16) or []
    except Exception:  # noqa: BLE001
        return []

    total_px = sum(c for c, _ in counts)
    if total_px <= 0:
        return []

    raw_clusters: list[list[Any]] = []
    for count, idx in sorted(counts, key=lambda x: -x[0]):
        base = idx * 3
        if base + 2 >= len(palette):
            continue
        r, g, b = palette[base], palette[base + 1], palette[base + 2]
        l_v, a_v, b_v = rgb_to_lab(r, g, b)
        ratio = count / total_px
        # Merge visually identical buckets (ΔE < 10)
        merged = False
        for cl in raw_clusters:
            de = math.sqrt((l_v - cl[2]) ** 2 + (a_v - cl[3]) ** 2 + (b_v - cl[4]) ** 2)
            if de < 10.0:
                cl[6] += ratio
                merged = True
                break
        if not merged:
            chroma = math.sqrt(a_v * a_v + b_v * b_v)
            raw_clusters.append([0, rgb_to_hex(r, g, b), l_v, a_v, b_v, chroma, ratio])

    raw_clusters.sort(key=lambda cl: -cl[6])
    out: list[tuple[int, str, float, float, float, float, float]] = []
    for rank, cl in enumerate(raw_clusters[:max_colors]):
        out.append(
            (
                rank,
                str(cl[1]),
                round(float(cl[2]), 2),
                round(float(cl[3]), 2),
                round(float(cl[4]), 2),
                round(float(cl[5]), 2),
                round(float(cl[6]), 4),
            )
        )
    return out


def upsert_content_colors(
    index_path: str,
    content_id: str,
    image_path: str,
    mtime_ns: int | None = None,
) -> bool:
    """Extract and store dominant colors for one content_id."""
    if not index_path or not content_id or not image_path:
        return False
    colors = extract_dominant_colors(image_path)
    if not colors:
        return False
    con = sqlite3.connect(
        _sqlite_uri(index_path), uri=True, timeout=5.0, isolation_level=None
    )
    try:
        con.execute("PRAGMA busy_timeout=5000")
        ensure_color_schema(con)
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM asset_colors WHERE content_id = ?", (content_id,))
        con.executemany(
            """
            INSERT INTO asset_colors
                (content_id, rank, hex, l, a, b, chroma, ratio, mtime_ns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(content_id, *row, mtime_ns) for row in colors],
        )
        con.execute("COMMIT")
        return True
    except sqlite3.Error:
        if con.in_transaction:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return False
    finally:
        con.close()


def matching_content_ids(
    index_path: str,
    color_spec: str,
    accuracy: float = 70.0,
) -> list[str] | None:
    """Return matching content_ids ordered by best color match, or None if invalid/unavailable."""
    spec = str(color_spec or "").strip().lower()
    if not spec or not index_path or not os.path.isfile(index_path):
        return None
    max_de = accuracy_to_delta_e(accuracy)
    try:
        con = _connect_ro(index_path, timeout=5.0)
    except sqlite3.Error:
        return None
    try:
        has_tbl = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_colors'"
        ).fetchone()
        if not has_tbl:
            return []
        if spec in ("achromatic", "gray", "grayscale", "bw"):
            # Monochrome / ink-wash / black-white-gray images: dominant colors all low chroma.
            max_chroma = max(6.0, max_de * 0.55)
            rows = con.execute(
                """
                SELECT content_id, SUM(ratio) AS bw_ratio
                  FROM asset_colors
                 WHERE chroma <= ?
                 GROUP BY content_id
                HAVING bw_ratio >= 0.55
                 ORDER BY bw_ratio DESC
                """,
                (max_chroma,),
            ).fetchall()
            return [str(r[0]) for r in rows]

        rgb = hex_to_rgb(spec)
        if rgb is None:
            return None
        l0, a0, b0 = rgb_to_lab(*rgb)
        d = max_de
        d2 = d * d
        # Min ratio scales gently with accuracy so tiny noise specks don't match at high accuracy.
        min_ratio = 0.08 if accuracy >= 50 else 0.05
        rows = con.execute(
            """
            SELECT content_id,
                   MIN(((l - ?) * (l - ?) + (a - ?) * (a - ?) + (b - ?) * (b - ?)) / (ratio + 0.25)) AS score
              FROM asset_colors
             WHERE l BETWEEN ? AND ?
               AND a BETWEEN ? AND ?
               AND b BETWEEN ? AND ?
               AND ratio >= ?
               AND ((l - ?) * (l - ?) + (a - ?) * (a - ?) + (b - ?) * (b - ?)) <= ?
             GROUP BY content_id
             ORDER BY score ASC
            """,
            (
                l0, l0, a0, a0, b0, b0,
                l0 - d, l0 + d,
                a0 - d, a0 + d,
                b0 - d, b0 + d,
                min_ratio,
                l0, l0, a0, a0, b0, b0,
                d2,
            ),
        ).fetchall()
        return [str(r[0]) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def color_index_status(index_path: str) -> dict[str, Any]:
    with _COLOR_LOCK:
        st = dict(_COLOR_STATE)
    if index_path and os.path.isfile(index_path):
        try:
            con = _connect_ro(index_path, timeout=3.0)
            try:
                has_tbl = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_colors'"
                ).fetchone()
                if has_tbl:
                    st["indexed_contents"] = int(
                        con.execute("SELECT COUNT(DISTINCT content_id) FROM asset_colors").fetchone()[0] or 0
                    )
                else:
                    st["indexed_contents"] = 0
            finally:
                con.close()
        except sqlite3.Error:
            pass
    return st


def build_color_index(
    index_path: str,
    items: list[tuple[str, str, int | None]],
    *,
    workers: int = 8,
    batch_size: int = 400,
) -> dict[str, int]:
    """Batch-extract dominant colors for (content_id, file_path, mtime_ns) items."""
    stats = {"total": len(items), "scanned": 0, "indexed": 0, "skipped": 0}
    if not index_path or not items:
        return stats

    con = sqlite3.connect(
        _sqlite_uri(index_path), uri=True, timeout=15.0, isolation_level=None
    )
    try:
        con.execute("PRAGMA busy_timeout=15000")
        ensure_color_schema(con)
        existing: dict[str, int | None] = {}
        for cid, mt in con.execute(
            "SELECT content_id, MAX(mtime_ns) FROM asset_colors GROUP BY content_id"
        ):
            existing[str(cid)] = mt
    finally:
        con.close()

    todo = [
        (cid, path, mt)
        for cid, path, mt in items
        if cid and path and (cid not in existing or (mt is not None and existing.get(cid) != mt))
    ]
    stats["skipped"] = len(items) - len(todo)
    with _COLOR_LOCK:
        _COLOR_STATE.update(
            state="running",
            total=len(todo),
            scanned=0,
            indexed=0,
            started_at=time.time(),
            finished_at=None,
            error=None,
        )

    def _work(entry: tuple[str, str, int | None]):
        cid, path, mt = entry
        cols = extract_dominant_colors(path)
        return cid, mt, cols

    buf: list[tuple[str, int | None, list[tuple[Any, ...]]]] = []

    def _flush() -> None:
        if not buf:
            return
        wcon = sqlite3.connect(
            _sqlite_uri(index_path), uri=True, timeout=15.0, isolation_level=None
        )
        try:
            wcon.execute("PRAGMA busy_timeout=15000")
            wcon.execute("BEGIN IMMEDIATE")
            cids = [(cid,) for cid, _, _ in buf]
            wcon.executemany("DELETE FROM asset_colors WHERE content_id = ?", cids)
            rows_to_insert = []
            for cid, mt, cols in buf:
                for row in cols:
                    rows_to_insert.append((cid, *row, mt))
            if rows_to_insert:
                wcon.executemany(
                    """
                    INSERT INTO asset_colors
                        (content_id, rank, hex, l, a, b, chroma, ratio, mtime_ns)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )
            wcon.execute("COMMIT")
        finally:
            wcon.close()
        buf.clear()

    try:
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            for cid, mt, cols in pool.map(_work, todo):
                stats["scanned"] += 1
                if cols:
                    buf.append((cid, mt, cols))
                    stats["indexed"] += 1
                if len(buf) >= batch_size:
                    _flush()
                    with _COLOR_LOCK:
                        _COLOR_STATE.update(
                            scanned=stats["scanned"],
                            indexed=stats["indexed"],
                        )
        _flush()
        with _COLOR_LOCK:
            _COLOR_STATE.update(
                state="done",
                scanned=stats["scanned"],
                indexed=stats["indexed"],
                finished_at=time.time(),
            )
    except Exception as exc:  # noqa: BLE001
        with _COLOR_LOCK:
            _COLOR_STATE.update(state="error", error=str(exc), finished_at=time.time())
        raise
    return stats
