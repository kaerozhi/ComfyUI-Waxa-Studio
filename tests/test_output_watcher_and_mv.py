"""Regression tests for MV roots/delta fixes and real-time output watcher."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import waxa_assets_mv  # noqa: E402
import waxa_output_watcher  # noqa: E402


EXT_GROUPS = {
    "image": (".png", ".jpg", ".jpeg", ".webp"),
    "video": (".mp4", ".webm"),
    "audio": (".mp3", ".wav"),
}


def _init_comfy_db(db_path: Path) -> None:
    con = sqlite3.connect(str(db_path))
    try:
        con.executescript(
            """
            CREATE TABLE tags (name VARCHAR(512) PRIMARY KEY);
            CREATE TABLE asset_contents (
                id VARCHAR(36) PRIMARY KEY,
                hash VARCHAR(256),
                size_bytes BIGINT NOT NULL,
                path TEXT NOT NULL,
                mtime_ns BIGINT,
                is_missing BOOLEAN DEFAULT 0 NOT NULL,
                created_at DATETIME NOT NULL
            );
            CREATE TABLE assets (
                id VARCHAR(36) PRIMARY KEY,
                content_id VARCHAR(36) NOT NULL,
                name VARCHAR(512) NOT NULL,
                mime_type VARCHAR(255),
                system_metadata JSON,
                job_id VARCHAR(36),
                user_metadata JSON,
                loader_path TEXT,
                preview_id VARCHAR(36),
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                last_access_time DATETIME
            );
            CREATE TABLE asset_tags (
                asset_id VARCHAR(36) NOT NULL,
                tag_name VARCHAR(512) NOT NULL,
                origin VARCHAR(32) NOT NULL,
                added_at DATETIME NOT NULL,
                PRIMARY KEY (asset_id, tag_name)
            );
            """
        )
        con.commit()
    finally:
        con.close()


class OutputWatcherAndMvTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.out_dir = self.base / "Output"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base / "comfyui.db"
        self.idx_path = self.base / "waxa_asset_flags.db"
        _init_comfy_db(self.db_path)

    def tearDown(self) -> None:
        waxa_output_watcher.stop_all_watchers()
        waxa_assets_mv.reset_state()
        self.tmp.cleanup()

    def test_ingest_new_file_and_idempotency(self) -> None:
        f = self.out_dir / "Projects" / "EP01" / "clip_001.mp4"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)

        self.assertEqual(
            waxa_output_watcher.ingest_output_file(str(self.db_path), str(f)),
            "inserted",
        )
        # Second call must be an idempotent no-op.
        self.assertEqual(
            waxa_output_watcher.ingest_output_file(str(self.db_path), str(f)),
            "exists",
        )
        # Empty / non-media / hidden files are skipped.
        empty = self.out_dir / "empty.png"
        empty.write_bytes(b"")
        self.assertEqual(
            waxa_output_watcher.ingest_output_file(str(self.db_path), str(empty)),
            "skipped",
        )
        txt = self.out_dir / "notes.txt"
        txt.write_text("hello", encoding="utf-8")
        self.assertEqual(
            waxa_output_watcher.ingest_output_file(str(self.db_path), str(txt)),
            "skipped",
        )

        con = sqlite3.connect(str(self.db_path))
        try:
            rows = con.execute(
                "SELECT a.name, a.mime_type, ac.is_missing, at.tag_name "
                "FROM assets a JOIN asset_contents ac ON ac.id=a.content_id "
                "JOIN asset_tags at ON at.asset_id=a.id"
            ).fetchall()
        finally:
            con.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], ("clip_001.mp4", "video/mp4", 0, "output"))

    def test_ingest_restores_is_missing_row_preserving_tags(self) -> None:
        f = self.out_dir / "Moss" / "img_001.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 128)
        abs_f = os.path.abspath(str(f))

        con = sqlite3.connect(str(self.db_path))
        try:
            con.execute("INSERT INTO tags (name) VALUES ('output'), ('missing'), ('hero')")
            con.execute(
                "INSERT INTO asset_contents (id, hash, size_bytes, path, mtime_ns, is_missing, created_at) "
                "VALUES ('c1', NULL, 10, ?, 100, 1, '2026-12-26 00:00:00')",
                (abs_f,),
            )
            con.execute(
                "INSERT INTO assets (id, content_id, name, mime_type, user_metadata, created_at, updated_at) "
                "VALUES ('a1', 'c1', 'img_001.png', 'image/png', '{\"waxa_rating\":5}', '2026-12-26 00:00:00', '2026-12-26 00:00:00')"
            )
            con.execute(
                "INSERT INTO asset_tags (asset_id, tag_name, origin, added_at) VALUES "
                "('a1', 'output', 'automatic', '2026-12-26 00:00:00'),"
                "('a1', 'missing', 'automatic', '2026-12-26 00:00:00'),"
                "('a1', 'hero', 'manual', '2026-12-26 00:00:00')"
            )
            con.commit()
        finally:
            con.close()

        res = waxa_output_watcher.ingest_output_file(str(self.db_path), str(f))
        self.assertEqual(res, "restored")

        con = sqlite3.connect(str(self.db_path))
        try:
            is_missing = con.execute("SELECT is_missing FROM asset_contents WHERE id='c1'").fetchone()[0]
            tags = {r[0] for r in con.execute("SELECT tag_name FROM asset_tags WHERE asset_id='a1'").fetchall()}
            meta = con.execute("SELECT user_metadata FROM assets WHERE id='a1'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(is_missing, 0)
        self.assertIn("hero", tags)
        self.assertIn("output", tags)
        self.assertNotIn("missing", tags)
        self.assertIn("waxa_rating", meta)

    def test_reconcile_and_mv_roots_and_missing_delta(self) -> None:
        f1 = self.out_dir / "shot_01.png"
        f1.write_bytes(b"\x89PNG\r\n\x1a\n" + b"a" * 32)
        stats = waxa_output_watcher.reconcile_output_directory(
            str(self.db_path), str(self.out_dir)
        )
        self.assertEqual(stats["inserted"], 1)
        self.assertEqual(stats["restored"], 0)

        # Build MV with a WRONG root prefix first: tag fallback must still classify source='output'.
        wrong_roots = {"output": str(self.base / "OtherOutput")}
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                str(self.db_path), str(self.idx_path), wrong_roots, EXT_GROUPS
            )
        )
        con = sqlite3.connect(str(self.idx_path))
        try:
            src = con.execute("SELECT source FROM waxa_asset_mv").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(src, "output")

        # Switching to the real roots invalidates is_current and try_sync_delta so roots_signature updates.
        real_roots = {"output": str(self.out_dir)}
        self.assertFalse(
            waxa_assets_mv.is_current(str(self.db_path), str(self.idx_path), real_roots)
        )
        self.assertFalse(
            waxa_assets_mv.try_sync_delta(
                str(self.db_path), str(self.idx_path), real_roots, EXT_GROUPS
            )
        )
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                str(self.db_path), str(self.idx_path), real_roots, EXT_GROUPS
            )
        )
        self.assertTrue(
            waxa_assets_mv.is_current(str(self.db_path), str(self.idx_path), real_roots)
        )
        # Different ephemeral temp dirs (ComfyUI 8188 vs standalone 8199) must NOT invalidate MV!
        roots_other_temp = {**real_roots, "temp": str(self.base / "OtherTemp")}
        self.assertTrue(
            waxa_assets_mv.is_current(str(self.db_path), str(self.idx_path), roots_other_temp)
        )

        # Mutate asset_contents.is_missing WITHOUT touching assets.updated_at:
        # try_sync_delta MUST return False (not silently stamp a fresh signature).
        con2 = sqlite3.connect(str(self.db_path))
        try:
            con2.execute("UPDATE asset_contents SET is_missing = 1")
            con2.commit()
        finally:
            con2.close()
        self.assertFalse(
            waxa_assets_mv.try_sync_delta(
                str(self.db_path), str(self.idx_path), real_roots, EXT_GROUPS
            )
        )

    def test_realtime_watcher_ingests_external_file(self) -> None:
        ingested = threading.Event()
        watcher = waxa_output_watcher.OutputDirectoryWatcher(
            str(self.db_path),
            str(self.out_dir),
            debounce_seconds=0.25,
            on_ingested=ingested.set,
            reconcile_on_start=False,
        )
        started = watcher.start()
        if not started:
            self.skipTest("watchdog not available")
        try:
            # Give Observer a brief moment to attach.
            time.sleep(0.2)
            ext_file = self.out_dir / "tela_clip_01.mp4"
            ext_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 128)
            self.assertTrue(ingested.wait(timeout=5.0), "Watcher did not ingest new file in time")
            con = sqlite3.connect(str(self.db_path))
            try:
                cnt = con.execute(
                    "SELECT COUNT(*) FROM assets WHERE name='tela_clip_01.mp4'"
                ).fetchone()[0]
            finally:
                con.close()
            self.assertEqual(cnt, 1)
        finally:
            watcher.stop()

    def test_delete_mv_rows_keeps_mv_current_without_rebuild(self) -> None:
        files = []
        for i in range(5):
            f = self.out_dir / f"batch_{i:02d}.png"
            f.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([i]) * 32)
            files.append(f)
        stats = waxa_output_watcher.reconcile_output_directory(
            str(self.db_path), str(self.out_dir)
        )
        self.assertEqual(stats["inserted"], 5)
        roots = {"output": str(self.out_dir)}
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                str(self.db_path), str(self.idx_path), roots, EXT_GROUPS
            )
        )
        self.assertTrue(
            waxa_assets_mv.is_current(str(self.db_path), str(self.idx_path), roots)
        )

        # Delete 3 rows from source DB and sync MV in-place via delete_mv_rows.
        con = sqlite3.connect(str(self.db_path))
        try:
            ids = [r[0] for r in con.execute("SELECT id FROM assets ORDER BY name LIMIT 3").fetchall()]
            ph = ",".join("?" * len(ids))
            con.execute(f"DELETE FROM asset_tags WHERE asset_id IN ({ph})", ids)
            con.execute(f"DELETE FROM assets WHERE id IN ({ph})", ids)
            con.commit()
        finally:
            con.close()

        self.assertTrue(
            waxa_assets_mv.delete_mv_rows(str(self.db_path), str(self.idx_path), ids)
        )
        self.assertTrue(
            waxa_assets_mv.is_current(str(self.db_path), str(self.idx_path), roots)
        )
        icon = sqlite3.connect(str(self.idx_path))
        try:
            rem = icon.execute("SELECT COUNT(*) FROM waxa_asset_mv").fetchone()[0]
        finally:
            icon.close()
        self.assertEqual(rem, 2)

    def test_archived_file_is_not_reimported_by_watcher_or_reconcile(self) -> None:
        archived_file = self.out_dir / "archived_keep_on_disk.png"
        archived_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"z" * 32)
        stats = waxa_output_watcher.reconcile_output_directory(
            str(self.db_path), str(self.out_dir)
        )
        self.assertEqual(stats["inserted"], 1)

        # Simulate archive (delete_file=False): delete assets + asset_tags, keep asset_contents (is_missing=0).
        con = sqlite3.connect(str(self.db_path))
        try:
            con.execute("DELETE FROM asset_tags")
            con.execute("DELETE FROM assets")
            con.commit()
        finally:
            con.close()

        # Neither reconcile nor direct ingest_file may re-import the archived file!
        stats2 = waxa_output_watcher.reconcile_output_directory(
            str(self.db_path), str(self.out_dir)
        )
        self.assertEqual(stats2["inserted"], 0)
        self.assertEqual(stats2["restored"], 0)
        status = waxa_output_watcher.ingest_output_file(str(self.db_path), str(archived_file))
        self.assertEqual(status, "exists")

        con = sqlite3.connect(str(self.db_path))
        try:
            cnt = con.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(cnt, 0)


if __name__ == "__main__":
    unittest.main()
