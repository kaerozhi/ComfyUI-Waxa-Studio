"""Batch auto-classification (Dry-Run / Apply / Rollback) & CIELAB color indexing.

Usage:
    # 1. Read-only Dry-Run across all visible output images (saves plan JSON):
    python scripts/batch_classify_and_color.py --dry-run --plan-out dry_run_plan.json

    # 2. Apply a verified plan to comfyui.db (writes rollback backup JSON first):
    python scripts/batch_classify_and_color.py --apply dry_run_plan.json --backup-out backup.json

    # 3. Roll back an applied run:
    python scripts/batch_classify_and_color.py --rollback backup.json

    # 4. Build CIELAB color index in waxa_asset_flags.db (non-destructive):
    python scripts/batch_classify_and_color.py --colors
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import assets_query_read as aqr  # noqa: E402
import waxa_auto_tagger  # noqa: E402
import waxa_colors  # noqa: E402

DEFAULT_USER_DIR = Path(r"D:\AI\Kaero")
DEFAULT_COMFY_DB = DEFAULT_USER_DIR / "comfyui.db"
DEFAULT_FLAGS_DB = DEFAULT_USER_DIR / "waxa_asset_flags.db"
DEFAULT_STUDIO_DB = DEFAULT_USER_DIR / "default" / "comfyui-waxa-tools" / "waxa_studio.db"


def _load_studio_context(studio_db: Path) -> tuple[dict[str, str], list[str]]:
    """Return (asset_id -> studio_type, list_of_project_character_names)."""
    type_by_asset: dict[str, str] = {}
    char_names: list[str] = []
    if not studio_db.is_file():
        return type_by_asset, char_names
    con = sqlite3.connect(f"file:{studio_db}?mode=ro", uri=True)
    try:
        try:
            for aid, atype, name in con.execute(
                "SELECT active_asset_id, type, name FROM studio_assets WHERE active_asset_id IS NOT NULL"
            ):
                if aid and atype:
                    type_by_asset[str(aid)] = str(atype)
                if atype == "character" and name:
                    clean = str(name).strip()
                    if len(clean) >= 2 and clean not in char_names:
                        char_names.append(clean)
        except sqlite3.Error:
            pass
        try:
            for aid in con.execute(
                "SELECT asset_id FROM shot_versions WHERE asset_id IS NOT NULL"
            ):
                if aid and aid[0] and str(aid[0]) not in type_by_asset:
                    type_by_asset[str(aid[0])] = "storyboard_ref"
        except sqlite3.Error:
            pass
    finally:
        con.close()
    return type_by_asset, char_names


def _load_visible_images(flags_db: Path) -> list[tuple[str, str, str, str, int | None, str]]:
    """Return list of (asset_id, content_id, name, path, mtime_ns, resources)."""
    con = sqlite3.connect(f"file:{flags_db}?mode=ro", uri=True)
    try:
        return con.execute(
            """
            SELECT asset_id, content_id, name, path, mtime_ns, resources
              FROM waxa_asset_mv
             WHERE source = 'output'
               AND is_missing = 0
               AND kind = 'image'
               AND instr(path_key, '/examples/') = 0
               AND instr(path_key, '/civitai/') = 0
               AND instr(path_key, '/timeimagegallery/') = 0
            """
        ).fetchall()
    finally:
        con.close()


def run_dry_run(
    flags_db: Path,
    studio_db: Path,
    plan_out: Path,
    workers: int = 8,
) -> None:
    t0 = time.time()
    type_by_asset, char_names = _load_studio_context(studio_db)
    rows = _load_visible_images(flags_db)
    print(f"[dry-run] Loaded {len(rows)} visible output images, {len(type_by_asset)} studio-typed assets, {len(char_names)} project characters", flush=True)

    def _process(row: tuple[str, str, str, str, int | None, str]) -> dict[str, Any]:
        aid, cid, name, path, _mt, res_raw = row
        prompt = ""
        resources: Any = res_raw
        try:
            meta = aqr.read_generation_meta(path)
            if isinstance(meta, dict):
                prompt = str(meta.get("prompt") or "")
                if meta.get("resources"):
                    resources = meta["resources"]
        except Exception:
            pass
        classified = waxa_auto_tagger.classify_asset(
            path=path,
            name=name,
            prompt=prompt,
            resources=resources,
            studio_type=type_by_asset.get(aid, ""),
            project_char_names=char_names,
        )
        return {
            "asset_id": aid,
            "content_id": cid,
            "name": name,
            "path": path,
            "prompt_preview": prompt[:140].replace("\n", " "),
            "category": classified["category"],
            "content_rating": classified["content_rating"],
            "tags": classified["tags"],
        }

    plan: list[dict[str, Any]] = []
    cat_cnt: Counter[str] = Counter()
    cr_cnt: Counter[str] = Counter()
    tag_cnt: Counter[str] = Counter()
    by_cat_samples: dict[str, list[dict[str, Any]]] = {}
    by_cr_samples: dict[str, list[dict[str, Any]]] = {}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for i, item in enumerate(pool.map(_process, rows, chunksize=64), 1):
            plan.append(item)
            c = item["category"] or "(未分类)"
            r = item["content_rating"] or "(未分级)"
            cat_cnt[c] += 1
            cr_cnt[r] += 1
            for t in item["tags"]:
                tag_cnt[t] += 1
            # Reservoir sampling (up to 8 samples per bucket)
            for bucket, key in ((by_cat_samples, c), (by_cr_samples, r)):
                arr = bucket.setdefault(key, [])
                if len(arr) < 8:
                    arr.append(item)
                elif random.random() < 8.0 / max(1, cat_cnt[c] if bucket is by_cat_samples else cr_cnt[r]):
                    arr[random.randrange(len(arr))] = item
            if i % 10000 == 0:
                print(f"[dry-run] {i}/{len(rows)} ({time.time()-t0:.1f}s)", flush=True)

    plan_out.parent.mkdir(parents=True, exist_ok=True)
    # Write compact plan (omit prompt_preview to keep file small)
    compact = [
        {
            "asset_id": p["asset_id"],
            "category": p["category"],
            "content_rating": p["content_rating"],
            "tags": p["tags"],
        }
        for p in plan
    ]
    plan_out.write_text(json.dumps(compact, ensure_ascii=False), encoding="utf-8")

    summary = {
        "total": len(plan),
        "elapsed_s": round(time.time() - t0, 1),
        "categories": cat_cnt.most_common(),
        "content_ratings": cr_cnt.most_common(),
        "top_tags": tag_cnt.most_common(45),
        "unique_tags": len(tag_cnt),
        "samples_by_category": {
            k: [
                {
                    "name": s["name"],
                    "category": s["category"],
                    "content_rating": s["content_rating"],
                    "tags": s["tags"],
                    "prompt": s["prompt_preview"],
                }
                for s in v[:5]
            ]
            for k, v in by_cat_samples.items()
        },
        "samples_by_rating": {
            k: [
                {
                    "name": s["name"],
                    "category": s["category"],
                    "content_rating": s["content_rating"],
                    "tags": s["tags"],
                    "prompt": s["prompt_preview"],
                }
                for s in v[:4]
            ]
            for k, v in by_cr_samples.items()
        },
    }
    summary_path = plan_out.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[dry-run] Done in {summary['elapsed_s']}s -> {plan_out}")
    print("Categories:", summary["categories"])
    print("Content ratings:", summary["content_ratings"])
    print(f"Unique tags: {summary['unique_tags']}, Top 25:", summary["top_tags"][:25])


def run_apply(comfy_db: Path, plan_path: Path, backup_out: Path) -> None:
    t0 = time.time()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")

    con = sqlite3.connect(str(comfy_db), timeout=15.0, isolation_level=None)
    con.execute("PRAGMA busy_timeout=15000")
    backup: list[dict[str, Any]] = []
    updated = 0
    try:
        # Collect all unique tags first
        all_tags = sorted({t for item in plan for t in (item.get("tags") or []) if t})
        con.execute("BEGIN IMMEDIATE")
        con.executemany("INSERT OR IGNORE INTO tags (name) VALUES (?)", [(t,) for t in all_tags])
        con.execute("COMMIT")

        # Process in chunks of 500 with brief yields so live UI stays responsive
        for offset in range(0, len(plan), 500):
            chunk = plan[offset : offset + 500]
            aids = [item["asset_id"] for item in chunk]
            ph = ",".join("?" * len(aids))
            con.execute("BEGIN IMMEDIATE")
            existing_meta = {
                str(r[0]): r[1]
                for r in con.execute(f"SELECT id, user_metadata FROM assets WHERE id IN ({ph})", aids)
            }
            existing_tags: dict[str, set[str]] = {}
            for r in con.execute(f"SELECT asset_id, tag_name FROM asset_tags WHERE asset_id IN ({ph})", aids):
                existing_tags.setdefault(str(r[0]), set()).add(str(r[1]))

            tag_inserts: list[tuple[str, str, str]] = []
            meta_updates: list[tuple[str, str, str]] = []
            for item in chunk:
                aid = item["asset_id"]
                if aid not in existing_meta:
                    continue
                raw_meta = existing_meta[aid]
                try:
                    meta = json.loads(raw_meta or "{}")
                    if not isinstance(meta, dict):
                        meta = {}
                except Exception:
                    meta = {}
                cat = item.get("category") or ""
                cr = item.get("content_rating") or ""
                cur_tags = existing_tags.get(aid, set())
                added_tags = [t for t in (item.get("tags") or []) if t not in cur_tags]

                meta_changed = False
                if cat and not meta.get("waxa_category"):
                    meta["waxa_category"] = cat
                    meta_changed = True
                if cr and not meta.get("waxa_content_rating"):
                    meta["waxa_content_rating"] = cr
                    meta_changed = True

                if not meta_changed and not added_tags:
                    continue
                backup.append({
                    "asset_id": aid,
                    "old_user_metadata": raw_meta,
                    "added_tags": added_tags,
                })
                if meta_changed:
                    meta_updates.append((json.dumps(meta, ensure_ascii=False), now, aid))
                for t in added_tags:
                    tag_inserts.append((aid, t, now))
                updated += 1

            if meta_updates:
                con.executemany("UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?", meta_updates)
            if tag_inserts:
                con.executemany(
                    "INSERT OR IGNORE INTO asset_tags (asset_id, tag_name, origin, added_at) VALUES (?, ?, 'manual', ?)",
                    tag_inserts,
                )
            con.execute("COMMIT")
            time.sleep(0.02)
    finally:
        con.close()

    backup_out.parent.mkdir(parents=True, exist_ok=True)
    backup_out.write_text(json.dumps(backup, ensure_ascii=False), encoding="utf-8")
    print(f"[apply] Updated {updated} assets in {time.time()-t0:.1f}s. Rollback backup -> {backup_out}")


def run_rollback(comfy_db: Path, backup_path: Path) -> None:
    t0 = time.time()
    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    con = sqlite3.connect(str(comfy_db), timeout=15.0, isolation_level=None)
    con.execute("PRAGMA busy_timeout=15000")
    try:
        for offset in range(0, len(backup), 500):
            chunk = backup[offset : offset + 500]
            con.execute("BEGIN IMMEDIATE")
            for entry in chunk:
                aid = entry["asset_id"]
                con.execute(
                    "UPDATE assets SET user_metadata = ?, updated_at = ? WHERE id = ?",
                    (entry["old_user_metadata"], now, aid),
                )
                for t in entry.get("added_tags") or []:
                    con.execute("DELETE FROM asset_tags WHERE asset_id = ? AND tag_name = ?", (aid, t))
            con.execute("COMMIT")
            time.sleep(0.02)
    finally:
        con.close()
    print(f"[rollback] Restored {len(backup)} assets in {time.time()-t0:.1f}s")


def run_colors(flags_db: Path, workers: int = 8) -> None:
    t0 = time.time()
    rows = _load_visible_images(flags_db)
    # Deduplicate by content_id
    by_cid: dict[str, tuple[str, str, int | None]] = {}
    for _aid, cid, _name, path, mt, _res in rows:
        if cid and cid not in by_cid and path:
            by_cid[cid] = (cid, path, mt)
    items = list(by_cid.values())
    print(f"[colors] Indexing {len(items)} unique image contents with {workers} workers...", flush=True)
    stats = waxa_colors.build_color_index(str(flags_db), items, workers=workers)
    print(f"[colors] Done in {time.time()-t0:.1f}s: {stats}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", type=str, default="")
    ap.add_argument("--rollback", type=str, default="")
    ap.add_argument("--colors", action="store_true")
    ap.add_argument("--plan-out", type=str, default="dry_run_plan.json")
    ap.add_argument("--backup-out", type=str, default="classify_backup.json")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--comfy-db", type=str, default=str(DEFAULT_COMFY_DB))
    ap.add_argument("--flags-db", type=str, default=str(DEFAULT_FLAGS_DB))
    ap.add_argument("--studio-db", type=str, default=str(DEFAULT_STUDIO_DB))
    args = ap.parse_args()

    if args.dry_run:
        run_dry_run(Path(args.flags_db), Path(args.studio_db), Path(args.plan_out), workers=args.workers)
    if args.apply:
        run_apply(Path(args.comfy_db), Path(args.apply), Path(args.backup_out))
    if args.rollback:
        run_rollback(Path(args.comfy_db), Path(args.rollback))
    if args.colors:
        run_colors(Path(args.flags_db), workers=args.workers)


if __name__ == "__main__":
    main()
