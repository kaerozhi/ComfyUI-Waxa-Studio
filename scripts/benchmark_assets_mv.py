"""Synthetic benchmark for the materialized asset projection.

Creates a disposable SQLite database, never the user's real asset library:

    python scripts/benchmark_assets_mv.py --rows 100000 --json
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import waxa_assets_mv  # noqa: E402

EXTENSION_GROUPS = {
    "image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"),
    "video": (".mp4", ".webm", ".mov", ".mkv"),
    "audio": (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"),
}


def _create_source(path: str, rows: int) -> None:
    con = sqlite3.connect(path)
    try:
        con.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE asset_contents (
                id TEXT PRIMARY KEY,
                path TEXT,
                size_bytes INTEGER,
                mtime_ns INTEGER,
                is_missing INTEGER DEFAULT 0
            );
            CREATE TABLE assets (
                id TEXT PRIMARY KEY,
                content_id TEXT,
                name TEXT,
                mime_type TEXT,
                system_metadata TEXT,
                job_id TEXT,
                user_metadata TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE tags (name TEXT PRIMARY KEY);
            CREATE TABLE asset_tags (
                asset_id TEXT,
                tag_name TEXT,
                origin TEXT DEFAULT 'manual',
                added_at TEXT,
                PRIMARY KEY (asset_id, tag_name)
            );
            """
        )
        content_batch = []
        asset_batch = []
        tag_batch = []
        for index in range(rows):
            asset_id = f"asset-{index:07d}"
            content_id = f"content-{index:07d}"
            extension = (".png", ".jpg", ".mp4", ".mp3")[index % 4]
            meta = {
                "waxa_title": f"Title {index % 5000}",
                "waxa_rating": (index % 5) + 1 if index % 3 else None,
                "waxa_version": {
                    "set": f"set-{index % 10000}",
                    "index": index % 3,
                    "main": index % 3 == 0,
                },
            }
            stamp = f"2026-{1 + index % 12:02d}-{1 + index % 28:02d} 10:00:00"
            content_batch.append(
                (
                    content_id,
                    os.path.join(
                        "output", f"folder-{index % 1000:03d}", asset_id + extension
                    ),
                    1000 + index,
                    index,
                    0,
                )
            )
            asset_batch.append(
                (
                    asset_id,
                    content_id,
                    asset_id + extension,
                    "image/png" if index % 4 < 2 else "application/octet-stream",
                    None,
                    f"job-{index % 500}",
                    json.dumps(meta, separators=(",", ":")),
                    stamp,
                    stamp,
                )
            )
            tag_batch.extend(
                (
                    (asset_id, f"tag-{index % 200}", "manual", stamp),
                    (
                        asset_id,
                        f"waxa:rating:{(index % 5) + 1}",
                        "manual",
                        stamp,
                    ),
                )
            )
            if len(asset_batch) >= 2000:
                con.executemany(
                    "INSERT INTO asset_contents VALUES (?,?,?,?,?)", content_batch
                )
                con.executemany(
                    "INSERT INTO assets VALUES (?,?,?,?,?,?,?,?,?)", asset_batch
                )
                con.executemany(
                    "INSERT OR IGNORE INTO asset_tags VALUES (?,?,?,?)", tag_batch
                )
                content_batch.clear()
                asset_batch.clear()
                tag_batch.clear()
        if asset_batch:
            con.executemany(
                "INSERT INTO asset_contents VALUES (?,?,?,?,?)", content_batch
            )
            con.executemany(
                "INSERT INTO assets VALUES (?,?,?,?,?,?,?,?,?)", asset_batch
            )
            con.executemany(
                "INSERT OR IGNORE INTO asset_tags VALUES (?,?,?,?)", tag_batch
            )
        con.commit()
    finally:
        con.close()


def _median_query_ms(path: str, sql: str, repeats: int) -> float:
    con = sqlite3.connect(path)
    samples: list[float] = []
    try:
        for _ in range(repeats):
            started = time.perf_counter()
            rows = con.execute(sql).fetchall()
            samples.append((time.perf_counter() - started) * 1000)
            if len(rows) != 60:
                raise RuntimeError(f"expected 60 rows, got {len(rows)}")
    finally:
        con.close()
    return round(statistics.median(samples), 3)


def run(rows: int, repeats: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="waxa-mv-bench-") as tmp:
        source = os.path.join(tmp, "comfyui.db")
        index = os.path.join(tmp, "waxa_asset_flags.db")
        started = time.perf_counter()
        _create_source(source, rows)
        create_seconds = time.perf_counter() - started
        roots = {"output": "output"}

        started = time.perf_counter()
        cold_ok = waxa_assets_mv.refresh_materialized(
            source, index, roots, EXTENSION_GROUPS
        )
        cold_seconds = time.perf_counter() - started
        cold_state = waxa_assets_mv.build_state(index)

        started = time.perf_counter()
        unchanged_ok = waxa_assets_mv.refresh_materialized(
            source, index, roots, EXTENSION_GROUPS
        )
        unchanged_seconds = time.perf_counter() - started
        unchanged_state = waxa_assets_mv.build_state(index)

        con = sqlite3.connect(source)
        try:
            con.execute(
                "UPDATE assets SET user_metadata = ?, updated_at = ? "
                "WHERE id = 'asset-0000000'",
                (
                    json.dumps(
                        {
                            "waxa_title": "Changed",
                            "waxa_rating": 5,
                            "waxa_version": {"set": "set-0", "index": 0},
                        }
                    ),
                    "2026-12-16 12:00:00",
                ),
            )
            con.commit()
        finally:
            con.close()

        started = time.perf_counter()
        delta_ok = waxa_assets_mv.refresh_materialized(
            source, index, roots, EXTENSION_GROUPS
        )
        delta_seconds = time.perf_counter() - started
        delta_state = waxa_assets_mv.build_state(index)

        canonical_ms = _median_query_ms(
            source,
            """
            SELECT a.id
              FROM assets a
              JOIN asset_contents ac ON ac.id = a.content_id
             WHERE ac.is_missing = 0
               AND lower(ac.path) LIKE '%.png'
               AND lower(replace(ac.path, char(92), '/')) LIKE '%/folder-0%'
             ORDER BY ac.mtime_ns DESC
             LIMIT 60
            """,
            repeats,
        )
        mv_ms = _median_query_ms(
            index,
            """
            SELECT asset_id
              FROM waxa_asset_mv
             WHERE is_missing = 0
               AND kind = 'image'
               AND path_key LIKE '%/folder-0%'
             ORDER BY mtime_ns DESC
             LIMIT 60
            """,
            repeats,
        )
        return {
            "rows": rows,
            "ok": bool(cold_ok and unchanged_ok and delta_ok and cold_state["rows"] == rows),
            "create_seconds": round(create_seconds, 3),
            "cold_sync_seconds": round(cold_seconds, 3),
            "unchanged_sync_seconds": round(unchanged_seconds, 3),
            "single_row_sync_seconds": round(delta_seconds, 3),
            "single_row_sync": {
                "inserted": delta_state.get("inserted"),
                "updated": delta_state.get("updated"),
                "removed": delta_state.get("removed"),
                "unchanged": delta_state.get("unchanged"),
            },
            "unchanged_sync": {
                "inserted": unchanged_state.get("inserted"),
                "updated": unchanged_state.get("updated"),
                "removed": unchanged_state.get("removed"),
                "unchanged": unchanged_state.get("unchanged"),
            },
            "page_query_ms": {"canonical": canonical_ms, "materialized": mv_ms},
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.rows < 1 or args.repeats < 1:
        parser.error("--rows and --repeats must be positive")
    result = run(args.rows, args.repeats)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"{result['rows']:,} rows: cold={result['cold_sync_seconds']}s, "
            f"unchanged={result['unchanged_sync_seconds']}s, "
            f"one-row={result['single_row_sync_seconds']}s, "
            f"query canonical={result['page_query_ms']['canonical']}ms "
            f"vs mv={result['page_query_ms']['materialized']}ms"
        )
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
