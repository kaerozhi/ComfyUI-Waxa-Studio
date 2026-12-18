"""Benchmark project-detail hydration against a disposable synthetic asset library.

Creates a temporary ComfyUI-style assets.db and a studio project with a large
shot/asset count, then times ``get_project_full`` on a cold cache and on a warm
cache (marker + TTL reuse).  Never touches the user's real asset library.

    python scripts/benchmark_project_hydration.py --shots 92 --assets 300 --runs 7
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


def _build_assets_db(path: str, assets: int) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE asset_contents (id TEXT PRIMARY KEY, path TEXT, size_bytes INTEGER,
            mtime_ns INTEGER, is_missing INTEGER DEFAULT 0);
        CREATE TABLE assets (id TEXT PRIMARY KEY, name TEXT, mime_type TEXT, content_id TEXT,
            user_metadata TEXT, created_at TEXT);
        CREATE TABLE asset_tags (asset_id TEXT, tag_name TEXT, origin TEXT, added_at TEXT,
            PRIMARY KEY (asset_id, tag_name));
        """
    )
    contents: list[tuple[object, ...]] = []
    asset_rows: list[tuple[object, ...]] = []
    tags: list[tuple[object, ...]] = []
    for index in range(assets):
        aid = f"asset-{index:07d}"
        cid = f"content-{index:07d}"
        # Group every three assets into one version set, mirroring real take sets.
        set_key = f"set-{index // 3:05d}"
        meta = {
            "waxa_title": f"Title {index % 5000}",
            "waxa_description": f"Description {index % 5000}",
            "waxa_version": {"set": set_key, "index": index % 3, "main": index % 3 == 0},
        }
        fake_path = os.path.join("output", f"folder-{index % 100:03d}", aid + ".png")
        contents.append((cid, fake_path, 1000, index, 0))
        asset_rows.append(
            (aid, f"r{index}.png", "image/png", cid, json.dumps(meta, separators=(",", ":")), "2026-12-16 00:00:00")
        )
        tags.append((aid, f"tag-{index % 200}", "manual", "now"))
    con.executemany("INSERT INTO asset_contents VALUES (?,?,?,?,?)", contents)
    con.executemany(
        "INSERT INTO assets (id, name, mime_type, content_id, user_metadata, created_at)"
        " VALUES (?,?,?,?,?,?)",
        asset_rows,
    )
    con.executemany("INSERT INTO asset_tags VALUES (?,?,?,?)", tags)
    con.commit()
    con.close()


def run(shots: int, assets: int, runs: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="waxa-hydrate-bench-") as tmp:
        studio_db_path = os.path.join(tmp, "waxa_studio.db")
        assets_db_path = os.path.join(tmp, "comfyui.db")
        os.environ["WAXA_STUDIO_DB"] = studio_db_path
        os.environ["WAXA_ASSETS_DB"] = assets_db_path
        os.environ["WAXA_OUTPUT_DIR"] = os.path.join(tmp, "output")
        os.environ["WAXA_USER_DIR"] = os.path.join(tmp, "user")

        _build_assets_db(assets_db_path, assets)

        import studio_db  # noqa: E402

        project = studio_db.create_project({"title": "Hydration Benchmark"})
        ep = studio_db.list_episode_options(project["id"])[0]
        for index in range(shots):
            aid = f"asset-{index % assets:07d}"
            studio_db.create_shot(
                project["id"], ep["id"], {"title": f"镜头 {index}", "asset_id": aid}
            )
        for index in range(assets):
            studio_db.create_studio_asset(
                project["id"],
                {"type": "character", "name": f"设定 {index}", "active_asset_id": f"asset-{index:07d}"},
            )

        # Cold: first hydration after an empty cache.
        started = time.perf_counter()
        studio_db.get_project_full(project["id"])
        cold_ms = (time.perf_counter() - started) * 1000

        samples: list[float] = []
        for _ in range(runs):
            started = time.perf_counter()
            studio_db.get_project_full(project["id"])
            samples.append((time.perf_counter() - started) * 1000)

        warm_median = statistics.median(samples)
        return {
            "shots": shots,
            "assets": assets,
            "runs": runs,
            "cold_ms": round(cold_ms, 3),
            "warm_median_ms": round(warm_median, 3),
            "warm_min_ms": round(min(samples), 3),
            "warm_speedup": round(cold_ms / warm_median, 2) if warm_median else None,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", type=int, default=92)
    parser.add_argument("--assets", type=int, default=300)
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.shots < 1 or args.assets < 1 or args.runs < 1:
        parser.error("--shots/--assets/--runs must be positive")
    result = run(args.shots, args.assets, args.runs)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"{result['shots']} shots / {result['assets']} assets: "
            f"cold={result['cold_ms']}ms, warm median={result['warm_median_ms']}ms "
            f"(min {result['warm_min_ms']}ms, warm x{result['warm_speedup']})"
        )


if __name__ == "__main__":
    main()
