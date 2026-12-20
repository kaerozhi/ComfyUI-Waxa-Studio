"""Phase 3 regressions: project summaries, materialized queries, batch APIs."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock


PACK_DIR = Path(__file__).resolve().parents[1]
if str(PACK_DIR) not in sys.path:
    sys.path.insert(0, str(PACK_DIR))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_phase3_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_phase3_pkg"] = pkg


def _load(module_name: str, filename: str):
    existing = sys.modules.get(f"waxa_phase3_pkg.{module_name}")
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(
        f"waxa_phase3_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_phase3_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
waxa_sqlite = _load("waxa_sqlite", "waxa_sqlite.py")
waxa_assets_mv = _load("waxa_assets_mv", "waxa_assets_mv.py")
waxa_asset_batch = _load("waxa_asset_batch", "waxa_asset_batch.py")
waxa_projects_query = _load("waxa_projects_query", "waxa_projects_query.py")
studio_db = _load("studio_db", "studio_db.py")
assets_query = _load("assets_query", "assets_query.py")
publish_targets = _load("publish_targets", "publish_targets.py")


_ENV_KEYS = (
    "WAXA_STUDIO_DB",
    "WAXA_OUTPUT_DIR",
    "WAXA_INPUT_DIR",
    "WAXA_USER_DIR",
    "WAXA_ASSETS_DB",
    "WAXA_DISABLE_ASSET_MV",
    "WAXA_OPERATION_LOG",
    "LOCALAPPDATA",
)


class _Isolated(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.tmp = tempfile.TemporaryDirectory(prefix="waxa-phase3-")
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.base = base
        self.out_dir = os.path.join(base, "output")
        self.input_dir = os.path.join(base, "input")
        self.user_dir = os.path.join(base, "user")
        for path in (self.out_dir, self.input_dir, self.user_dir):
            os.makedirs(path, exist_ok=True)
        self.assets_db = os.path.join(self.user_dir, "comfyui.db")
        os.environ["WAXA_STUDIO_DB"] = os.path.join(base, "waxa_studio.db")
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_INPUT_DIR"] = self.input_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_ASSETS_DB"] = self.assets_db
        os.environ["LOCALAPPDATA"] = os.path.join(base, "localappdata")
        os.environ["WAXA_DISABLE_ASSET_MV"] = "1"
        studio_db._INITIALIZED_PATH = None
        waxa_assets_mv.reset_state()

    def tearDown(self) -> None:
        studio_db._INITIALIZED_PATH = None
        waxa_assets_mv.reset_state()
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class ProjectSummaryTests(_Isolated):
    def test_summary_is_read_only_and_revision_changes(self) -> None:
        proj = studio_db.create_project({"title": "项目 A"})
        pid = proj["id"]
        ep = proj["episodes"][0]
        shot = studio_db.create_shot(
            pid, ep["id"], {"title": "镜头一", "asset_id": "a1"}
        )
        summary1 = studio_db.get_project_summary(pid)
        self.assertIsNotNone(summary1)
        self.assertNotIn("shots", summary1)
        self.assertNotIn("assets", summary1)
        self.assertNotIn("documents", summary1)
        self.assertEqual(summary1["counts"]["episodes"], 1)
        self.assertEqual(summary1["counts"]["shots"], 1)
        self.assertEqual(summary1["episodes"][0]["id"], ep["id"])
        sig1 = summary1["signature"]

        # Two writes inside the same second must still change the revision.
        studio_db.update_project(pid, {"title": "项目 B"})
        studio_db.update_project(pid, {"description": "changed"})
        studio_db.update_shot(pid, shot["id"], {"title": "镜头二"})
        summary2 = studio_db.get_project_summary(pid)
        self.assertNotEqual(summary2["signature"], sig1)
        self.assertGreater(summary2["revision"], summary1["revision"])

        full = studio_db.get_project_full(pid)
        self.assertEqual(full["signature"], summary2["signature"])
        self.assertIn("signature", full)

    def test_summary_and_full_do_not_write_studio_db(self) -> None:
        proj = studio_db.create_project({"title": "只读检查"})
        pid = proj["id"]
        studio_db.create_shot(
            pid, proj["episodes"][0]["id"], {"title": "镜头", "asset_id": "a1"}
        )
        observer = sqlite3.connect(os.environ["WAXA_STUDIO_DB"])
        try:
            before = observer.execute("PRAGMA data_version").fetchone()[0]
            with mock.patch.object(
                studio_db,
                "resolve_media_map",
                side_effect=AssertionError("summary resolved media"),
            ), mock.patch.object(
                studio_db,
                "resolve_library_versions",
                side_effect=AssertionError("summary resolved versions"),
            ), mock.patch.object(
                studio_db,
                "get_asset_attrs_map",
                side_effect=AssertionError("summary resolved attrs"),
            ):
                summary = studio_db.get_project_summary(pid)
            self.assertTrue(summary["signature"])
            studio_db.list_projects()
            studio_db.get_project_summary(pid)
            studio_db.get_project_full(pid)
            after = observer.execute("PRAGMA data_version").fetchone()[0]
        finally:
            observer.close()
        self.assertEqual(before, after)

    def test_deleting_project_removes_its_revision_marker(self) -> None:
        proj = studio_db.create_project({"title": "待删除项目"})
        self.assertTrue(studio_db.delete_project(proj["id"]))
        con = sqlite3.connect(os.environ["WAXA_STUDIO_DB"])
        try:
            remaining = con.execute(
                "SELECT COUNT(*) FROM project_revisions WHERE project_id = ?",
                (proj["id"],),
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(remaining, 0)

    def test_project_summary_route(self) -> None:
        proj = studio_db.create_project({"title": "路由摘要"})
        from aiohttp import web

        app = web.Application()
        app.router.add_get("/waxa/projects/summary", _projects().project_summary)
        app.router.add_get("/waxa/projects/get", _projects().project_get)

        async def run():
            from aiohttp.test_utils import TestClient, TestServer

            async with TestClient(TestServer(app)) as client:
                response = await client.get(
                    f"/waxa/projects/summary?id={proj['id']}"
                )
                self.assertEqual(response.status, 200)
                data = await response.json()
                self.assertEqual(data["id"], proj["id"])
                self.assertIn("counts", data)
                alias = await client.get(
                    f"/waxa/projects/get?id={proj['id']}&view=summary"
                )
                alias_data = await alias.json()
                self.assertIn("counts", alias_data)

        asyncio.run(run())


class GeneralSettingsTests(_Isolated):
    def test_hide_archived_defaults_true_and_roundtrips(self) -> None:
        self.assertTrue(publish_targets.hide_archived())
        publish_targets._write_settings(
            {
                "general": {
                    "hidden_folders": ["secret"],
                    "output_only": True,
                    "hide_archived": False,
                }
            }
        )
        self.assertFalse(publish_targets.hide_archived())
        self.assertTrue(publish_targets.output_only())
        self.assertEqual(publish_targets.hidden_folders(), ["secret"])

        # Older settings files without the key keep the default (hidden).
        with open(publish_targets._settings_path(), "w", encoding="utf-8") as handle:
            json.dump({"general": {"hidden_folders": []}}, handle)
        self.assertTrue(publish_targets.hide_archived())


def _projects():
    return _load("projects", "projects.py")


def _create_assets_db(
    path: str, output_dir: str | None = None, input_dir: str | None = None
) -> None:
    con = sqlite3.connect(path)
    try:
        con.executescript(
            """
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
        base = os.path.dirname(path)
        output = output_dir or os.path.join(base, "output")
        input_dir = input_dir or os.path.join(base, "input")
        contents = [
            ("c1", os.path.join(output, "a.png"), 300, 300, 0),
            ("c2", os.path.join(output, "sub", "b.jpg"), 200, 200, 0),
            ("c3", os.path.join(output, "sub", "deep", "c.png"), 100, 100, 0),
            ("c4", os.path.join(input_dir, "d.mp4"), 400, 400, 0),
            ("c5", os.path.join(output, "secret", "e.png"), 500, 500, 0),
            ("c6", "C:/models/f.safetensors", 600, 600, 0),
            ("c7", os.path.join(output, "g.mp3"), 700, 700, 0),
        ]
        con.executemany("INSERT INTO asset_contents VALUES (?,?,?,?,?)", contents)
        assets = [
            (
                "a1",
                "c1",
                "Hero.png",
                "image/png",
                None,
                "job1",
                json.dumps(
                    {
                        "waxa_title": "Hero",
                        "waxa_description": "A cat",
                        "waxa_rating": 5,
                        "waxa_version": {"set": "s1", "index": 1, "main": True},
                    }
                ),
                "2026-12-01 10:00:00",
                "2026-12-01 10:00:00",
            ),
            (
                "a2",
                "c2",
                "Second.jpg",
                "image/jpeg",
                None,
                "job1",
                json.dumps(
                    {
                        "waxa_title": "Second",
                        "waxa_rating": 3,
                        "waxa_version": {"set": "s1", "index": 0, "main": False},
                    }
                ),
                "2026-12-02 10:00:00",
                "2026-12-02 10:00:00",
            ),
            (
                "a3",
                "c3",
                "plain.png",
                "image/png",
                "{}",
                None,
                None,
                "2026-12-03 10:00:00",
                "2026-12-03 10:00:00",
            ),
            (
                "a4",
                "c4",
                "scene.mp4",
                "video/mp4",
                None,
                None,
                json.dumps({"waxa_rating": 1}),
                "2026-12-04 10:00:00",
                "2026-12-04 10:00:00",
            ),
            (
                "a5",
                "c5",
                "hidden.png",
                "image/png",
                None,
                None,
                "{}",
                "2026-12-05 10:00:00",
                "2026-12-05 10:00:00",
            ),
            (
                "a6",
                "c6",
                "model.safetensors",
                "application/octet-stream",
                None,
                None,
                "{}",
                "2026-12-06 10:00:00",
                "2026-12-06 10:00:00",
            ),
            (
                "a7",
                "c7",
                "sound.mp3",
                "audio/mpeg",
                None,
                None,
                json.dumps({"waxa_version": {"set": "s2", "index": 0}}),
                "2026-12-07 10:00:00",
                "2026-12-07 10:00:00",
            ),
        ]
        con.executemany(
            "INSERT INTO assets (id, content_id, name, mime_type, system_metadata, "
            "job_id, user_metadata, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            assets,
        )
        tags = ["hero", "waxa:rating:5", "input", "scene", "missing"]
        con.executemany("INSERT OR IGNORE INTO tags VALUES (?)", [(t,) for t in tags])
        links = [
            ("a1", "hero", "manual"),
            ("a1", "waxa:rating:5", "manual"),
            ("a1", "input", "automatic"),
            ("a2", "scene", "manual"),
            ("a2", "missing", "automatic"),
        ]
        con.executemany(
            "INSERT INTO asset_tags (asset_id, tag_name, origin, added_at) "
            "VALUES (?, ?, ?, '2026-12-01 10:00:00')",
            links,
        )
        con.commit()
    finally:
        con.close()


class MaterializedQueryTests(_Isolated):
    def setUp(self) -> None:
        super().setUp()
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)

    def _queries(self):
        return [
            {"source": "media"},
            {"source": "media", "rating": "5"},
            {"source": "media", "tag": "hero"},
            {"source": "media", "version": "main"},
            {"source": "media", "folder": "sub", "folder_recursive": "0"},
            {"source": "media", "q": "hero"},
            {"source": "media", "q": "cat OR scene"},
            {"source": "media", "q": "-scene"},
            {"source": "media", "has_meta": "1"},
            {"source": "input"},
            {"source": "all", "media_type": "video"},
            {"source": "media", "sort": "name", "order": "asc", "limit": "2"},
            {
                "source": "media",
                "sort": "size",
                "order": "desc",
                "limit": "2",
                "offset": "2",
            },
        ]

    def test_materialized_results_match_canonical_queries(self) -> None:
        fallback = {}
        for index, query in enumerate(self._queries()):
            payload = assets_query._query_sync(query)
            self.assertNotIn("error", payload)
            fallback[index] = (
                [item["id"] for item in payload["assets"]],
                payload["total"],
                payload["has_more"],
                [item.get("has_workflow") for item in payload["assets"]],
                [item["tags"] for item in payload["assets"]],
            )
        stats_before = assets_query._stats_sync()

        index_path = assets_query._index_path()
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                self.assets_db,
                index_path,
                assets_query._mv_roots(),
                assets_query.EXTENSION_GROUPS,
            )
        )
        os.environ["WAXA_DISABLE_ASSET_MV"] = "0"
        self.assertTrue(assets_query._mv_usable())
        self.assertEqual(assets_query._stats_sync(), stats_before)
        for index, query in enumerate(self._queries()):
            payload = assets_query._query_sync(query)
            self.assertNotIn("error", payload)
            got = (
                [item["id"] for item in payload["assets"]],
                payload["total"],
                payload["has_more"],
                [item.get("has_workflow") for item in payload["assets"]],
                [item["tags"] for item in payload["assets"]],
            )
            self.assertEqual(got, fallback[index], f"query #{index}: {query}")

    def test_flags_and_hidden_folder_follow_projection(self) -> None:
        index_path = assets_query._index_path()
        con = sqlite3.connect(index_path)
        try:
            con.executescript(
                """
                CREATE TABLE flags (
                    content_id TEXT PRIMARY KEY,
                    path TEXT,
                    mtime_ns INTEGER,
                    has_workflow INTEGER DEFAULT 0,
                    has_prompt INTEGER DEFAULT 0,
                    checked_at REAL,
                    resources TEXT
                );
                CREATE TABLE waxa_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO flags VALUES ('c1', '', 0, 1, 1, 1.0, 'lora:hero');
                INSERT INTO waxa_meta VALUES ('flags_version', 'flags-1');
                """
            )
            con.commit()
        finally:
            con.close()
        settings_dir = os.path.join(
            self.user_dir, "default", "comfyui-waxa-tools"
        )
        os.makedirs(settings_dir, exist_ok=True)
        settings_path = os.path.join(settings_dir, "publish_targets.json")
        with open(settings_path, "w", encoding="utf-8") as handle:
            json.dump(
                {"general": {"hidden_folders": ["secret"], "output_only": False}},
                handle,
            )

        os.environ["WAXA_DISABLE_ASSET_MV"] = "1"
        fallback = assets_query._query_sync(
            {"source": "media", "has_workflow": "1"}
        )
        self.assertEqual([item["id"] for item in fallback["assets"]], ["a1"])
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                self.assets_db,
                index_path,
                assets_query._mv_roots(),
                assets_query.EXTENSION_GROUPS,
            )
        )
        os.environ["WAXA_DISABLE_ASSET_MV"] = "0"
        self.assertTrue(assets_query._mv_usable())
        mv_payload = assets_query._query_sync(
            {"source": "media", "has_workflow": "1"}
        )
        self.assertEqual(mv_payload["assets"][0]["id"], "a1")
        self.assertTrue(mv_payload["assets"][0]["has_workflow"])
        hidden = assets_query._query_sync({"source": "media"})
        self.assertNotIn("a5", [item["id"] for item in hidden["assets"]])

    def test_incremental_sync_only_rewrites_changed_assets(self) -> None:
        index_path = assets_query._index_path()
        roots = assets_query._mv_roots()
        groups = assets_query.EXTENSION_GROUPS
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                self.assets_db, index_path, roots, groups
            )
        )
        first = waxa_assets_mv.build_state(index_path)
        self.assertEqual(
            (first["inserted"], first["updated"], first["removed"]),
            (7, 0, 0),
        )

        con = sqlite3.connect(self.assets_db)
        try:
            changed_meta = json.dumps(
                {"waxa_title": "Changed", "waxa_rating": 2}
            )
            con.execute(
                "UPDATE assets SET name = 'renamed.png', user_metadata = ?, "
                "updated_at = '2026-12-10 10:00:00' WHERE id = 'a1'",
                (changed_meta,),
            )
            con.execute(
                "DELETE FROM asset_tags WHERE asset_id = 'a1' "
                "AND tag_name = 'hero'"
            )
            con.execute(
                "INSERT INTO tags VALUES ('fresh') ON CONFLICT DO NOTHING"
            )
            con.execute(
                "INSERT INTO asset_tags VALUES "
                "('a1', 'fresh', 'manual', '2026-12-10 10:00:00')"
            )
            con.execute(
                "UPDATE asset_contents SET path = ?, size_bytes = 999, "
                "mtime_ns = 999 WHERE id = 'c2'",
                (os.path.join(self.out_dir, "moved", "second.jpg"),),
            )
            con.execute(
                "INSERT INTO asset_tags VALUES "
                "('a4', 'tag-only', 'manual', '2026-12-10 10:00:00')"
            )
            con.execute("DELETE FROM assets WHERE id = 'a3'")
            con.execute(
                "INSERT INTO asset_contents VALUES (?, ?, ?, ?, ?)",
                ("c8", os.path.join(self.out_dir, "new.png"), 10, 10, 0),
            )
            con.execute(
                "INSERT INTO assets (id, content_id, name, mime_type, "
                "system_metadata, job_id, user_metadata, created_at, updated_at) "
                "VALUES ('a8', 'c8', 'new.png', 'image/png', NULL, '', '{}', "
                "'2026-12-10 10:00:00', '2026-12-10 10:00:00')"
            )
            con.commit()
        finally:
            con.close()

        old_rows = {}
        observer = sqlite3.connect(index_path)
        try:
            for asset_id, fingerprint in observer.execute(
                "SELECT asset_id, fingerprint FROM waxa_asset_mv"
            ):
                old_rows[asset_id] = fingerprint
        finally:
            observer.close()

        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                self.assets_db, index_path, roots, groups
            )
        )
        second = waxa_assets_mv.build_state(index_path)
        self.assertEqual(second["inserted"], 1)
        self.assertEqual(second["updated"], 3)
        self.assertEqual(second["removed"], 1)
        self.assertEqual(second["unchanged"], 3)

        observer = sqlite3.connect(index_path)
        try:
            rows = {
                row[0]: row[1:]
                for row in observer.execute(
                    "SELECT asset_id, name, rating, path, tags, fingerprint "
                    "FROM waxa_asset_mv"
                )
            }
        finally:
            observer.close()
        self.assertNotIn("a3", rows)
        self.assertEqual(rows["a1"][0], "renamed.png")
        self.assertEqual(rows["a1"][1], 2)
        self.assertEqual(
            set(rows["a1"][3].split("\x1f")),
            {"fresh", "input", "waxa:rating:5"},
        )
        self.assertTrue(
            rows["a2"][2].replace("\\", "/").endswith("moved/second.jpg")
        )
        self.assertIn("tag-only", rows["a4"][3])
        self.assertIn("a8", rows)
        # Unchanged rows must not be deleted/reinserted or rewritten.
        self.assertEqual(rows["a5"][4], old_rows["a5"])
        self.assertEqual(rows["a6"][4], old_rows["a6"])
        self.assertEqual(rows["a7"][4], old_rows["a7"])
        self.assertTrue(assets_query._mv_usable() is False)
        os.environ["WAXA_DISABLE_ASSET_MV"] = "0"
        self.assertTrue(assets_query._mv_usable())

    def test_background_refresh_is_throttled(self) -> None:
        index_path = assets_query._index_path()
        with mock.patch.object(waxa_assets_mv, "_min_interval", return_value=60.0):
            with waxa_assets_mv._LOCK:
                waxa_assets_mv._LAST_STARTED[index_path] = time.monotonic()
            started = waxa_assets_mv.start_background(
                self.assets_db,
                index_path,
                assets_query._mv_roots(),
                assets_query.EXTENSION_GROUPS,
            )
            self.assertFalse(started)
            self.assertIn(index_path, waxa_assets_mv._TIMERS)
            timer = waxa_assets_mv._TIMERS[index_path]
            self.assertTrue(timer.daemon)
            # A second request reuses the single pending timer instead of
            # queueing another worker.
            self.assertFalse(
                waxa_assets_mv.start_background(
                    self.assets_db,
                    index_path,
                    assets_query._mv_roots(),
                    assets_query.EXTENSION_GROUPS,
                )
            )
            self.assertEqual(len(waxa_assets_mv._TIMERS), 1)


class BatchOperationTests(_Isolated):
    def setUp(self) -> None:
        super().setUp()
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)

    def test_batch_rating_and_tags_use_single_transaction(self) -> None:
        con = sqlite3.connect(self.assets_db)
        before = con.execute(
            "SELECT updated_at FROM assets WHERE id = 'a1'"
        ).fetchone()[0]
        con.close()
        rated = waxa_asset_batch.batch_rate(
            self.assets_db, ["a1", "missing"], 4
        )
        self.assertTrue(rated["ok"])
        self.assertEqual(rated["updated"], ["a1"])
        self.assertEqual(rated["missing"], ["missing"])

        con = sqlite3.connect(self.assets_db)
        meta = json.loads(
            con.execute(
                "SELECT user_metadata FROM assets WHERE id='a1'"
            ).fetchone()[0]
        )
        old_rating = con.execute(
            "SELECT COUNT(*) FROM asset_tags WHERE asset_id='a1' "
            "AND tag_name='waxa:rating:5'"
        ).fetchone()[0]
        new_rating = con.execute(
            "SELECT COUNT(*) FROM asset_tags WHERE asset_id='a1' "
            "AND tag_name='waxa:rating:4'"
        ).fetchone()[0]
        after = con.execute(
            "SELECT updated_at FROM assets WHERE id='a1'"
        ).fetchone()[0]
        con.close()
        self.assertEqual(meta["waxa_rating"], 4)
        self.assertEqual((old_rating, new_rating), (0, 1))
        self.assertNotEqual(before, after)

        # Automatic tags survive explicit removal and are reported.
        added = waxa_asset_batch.batch_tags(
            self.assets_db, ["a1"], ["new", "hero"]
        )
        self.assertTrue(added["ok"])
        self.assertEqual(added["updated"], ["a1"])
        removed = waxa_asset_batch.batch_tags(
            self.assets_db, ["a1"], ["input", "hero", "new"], remove=True
        )
        self.assertTrue(removed["ok"])
        self.assertEqual(removed["protected"], {"a1": ["input"]})
        con = sqlite3.connect(self.assets_db)
        tags = {
            row[0]
            for row in con.execute(
                "SELECT tag_name FROM asset_tags WHERE asset_id='a1'"
            )
        }
        con.close()
        self.assertIn("input", tags)
        self.assertNotIn("hero", tags)
        self.assertNotIn("new", tags)

    def test_batch_dispatcher_and_delete(self) -> None:
        payload, status = assets_query._asset_batch_sync(
            {"action": "rate", "ids": ["a1"], "rating": 2}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["updated_count"], 1)
        bad, status = assets_query._asset_batch_sync({"action": "nope", "ids": ["a1"]})
        self.assertEqual((status, bad["error"]), (400, "unknown_action"))

        deleted, status = assets_query._asset_batch_sync(
            {"action": "delete", "ids": ["a2", "missing"], "delete_file": False}
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted_count"], 1)
        self.assertEqual(deleted["failed_count"], 1)
        con = sqlite3.connect(self.assets_db)
        remaining = con.execute("SELECT COUNT(*) FROM assets WHERE id='a2'").fetchone()[0]
        con.close()
        self.assertEqual(remaining, 0)


class AssetPickerProjectExclusionTests(_Isolated):
    """The storyboard picker hides assets already used by other projects."""

    def setUp(self) -> None:
        super().setUp()
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)
        self.current = studio_db.create_project({"title": "当前项目"})
        self.other = studio_db.create_project({"title": "其他项目"})
        self.current_ep = self.current["episodes"][0]["id"]
        self.current_ep2 = studio_db.create_episode(
            self.current["id"], {"code": "EP02", "title": "第二集"}
        )["id"]

        # Current project owns a3; it must stay selectable while editing it.
        studio_db.create_shot(
            self.current["id"],
            self.current_ep,
            {"title": "当前分镜", "asset_id": "a3"},
        )
        # The same project's other episode owns a5; it is only hidden when the
        # "其他单集资产" switch is enabled.
        studio_db.create_shot(
            self.current["id"],
            self.current_ep2,
            {"title": "第二集分镜", "asset_id": "a5"},
        )

        # Other project references a1 (shot), a2 (studio asset), a4 (cut) and
        # a7 (project cover).
        other_id = self.other["id"]
        other_ep = self.other["episodes"][0]["id"]
        studio_db.create_shot(
            other_id, other_ep, {"title": "其他分镜", "asset_id": "a1"}
        )
        studio_db.create_studio_asset(
            other_id,
            {"type": "prop", "name": "其他设定", "active_asset_id": "a2"},
        )
        studio_db.record_cut(other_id, other_ep, "其他成片", "a4", 1.0)
        studio_db.update_project(other_id, {"cover_asset_id": "a7"})
        self.excluded = {"a1", "a2", "a4", "a7"}

    def _pick(self, exclude_project_id: str = "", **extra):
        query = {
            "source": "media",
            "sort": "generated",
            "order": "desc",
            "limit": "50",
        }
        if exclude_project_id:
            query["exclude_project_id"] = exclude_project_id
        query.update(extra)
        payload = assets_query._query_sync(query)
        self.assertNotIn("error", payload)
        return [item["id"] for item in payload["assets"]], payload

    def test_exclude_project_filters_before_paging(self) -> None:
        baseline, _base_payload = self._pick()
        expected = [aid for aid in baseline if aid not in self.excluded]
        self.assertTrue(self.excluded.issubset(set(baseline)))
        self.assertIn("a3", expected)

        ids, payload = self._pick(self.current["id"])
        self.assertEqual(ids, expected)
        self.assertEqual(payload["total"], len(expected))

        # Walk one-item pages: filtering happens in SQL before LIMIT/OFFSET, so
        # the excluded rows never consume page slots.
        paged = []
        for offset in range(len(expected)):
            page, page_payload = self._pick(
                self.current["id"], limit="1", offset=str(offset)
            )
            paged.extend(page)
            self.assertEqual(page_payload["has_more"], offset + 1 < len(expected))
        self.assertEqual(paged, expected)

    def test_exclude_project_also_works_on_materialized_projection(self) -> None:
        extra = {
            "exclude_episode_project_id": self.current["id"],
            "exclude_episode_id": self.current_ep,
        }
        fallback_ids, _ = self._pick(self.current["id"], limit="2", **extra)
        index_path = assets_query._index_path()
        self.assertTrue(
            waxa_assets_mv.refresh_materialized(
                self.assets_db,
                index_path,
                assets_query._mv_roots(),
                assets_query.EXTENSION_GROUPS,
            )
        )
        os.environ["WAXA_DISABLE_ASSET_MV"] = "0"
        self.assertTrue(assets_query._mv_usable())
        mv_ids, mv_payload = self._pick(self.current["id"], limit="2", **extra)
        self.assertEqual(mv_ids, fallback_ids)
        self.assertEqual(
            mv_payload["total"],
            len([
                aid
                for aid in self._pick()[0]
                if aid not in self.excluded and aid != "a5"
            ]),
        )

    def test_exclude_other_episodes_is_independent_from_other_projects(self) -> None:
        baseline, _base_payload = self._pick()
        self.assertIn("a5", baseline)
        self.assertIn("a3", baseline)

        # Only "本项目其他单集" is enabled: a5 disappears, other-project
        # assets remain selectable and the current episode's a3 stays.
        ids_only_episode, payload = self._pick(
            exclude_episode_project_id=self.current["id"],
            exclude_episode_id=self.current_ep,
        )
        expected_episode = [aid for aid in baseline if aid != "a5"]
        self.assertEqual(ids_only_episode, expected_episode)
        self.assertEqual(payload["total"], len(expected_episode))
        self.assertIn("a1", ids_only_episode)
        self.assertIn("a3", ids_only_episode)

        # Both switches combine as a union before LIMIT/OFFSET, so excluded
        # rows never consume page slots.
        all_ids, _ = self._pick(
            exclude_project_id=self.current["id"],
            exclude_episode_project_id=self.current["id"],
            exclude_episode_id=self.current_ep,
        )
        expected = [
            aid for aid in baseline if aid not in self.excluded and aid != "a5"
        ]
        self.assertEqual(all_ids, expected)
        paged: list[str] = []
        for offset in range(len(expected)):
            page, payload = self._pick(
                exclude_project_id=self.current["id"],
                exclude_episode_project_id=self.current["id"],
                exclude_episode_id=self.current_ep,
                limit="1",
                offset=str(offset),
            )
            paged.extend(page)
            self.assertEqual(payload["has_more"], offset + 1 < len(expected))
        self.assertEqual(paged, expected)

    def test_exclude_self_episode_filters_archived_and_cuts_server_side(self) -> None:
        baseline, _ = self._pick()
        self.assertTrue({"a1", "a2", "a3"}.issubset(set(baseline)))
        archived = studio_db.create_shot(
            self.current["id"],
            self.current_ep,
            {"title": "已归档分镜", "asset_id": "a1"},
        )
        studio_db.archive_shots_batch(
            self.current["id"], [archived["id"]], archived=True
        )
        studio_db.record_cut(
            self.current["id"], self.current_ep, "本集成片", "a2", 1.0
        )
        expected = [aid for aid in baseline if aid not in {"a1", "a2", "a3"}]
        ids, payload = self._pick(
            exclude_self_episode_project_id=self.current["id"],
            exclude_self_episode_id=self.current_ep,
            limit="1",
        )
        self.assertEqual(payload["total"], len(expected))
        single, _ = self._pick(
            exclude_self_episode_project_id=self.current["id"],
            exclude_self_episode_id=self.current_ep,
        )
        self.assertEqual(single, expected)


class StoryboardImportPlacementTests(_Isolated):
    def test_project_add_clips_positions_in_order_and_act_zero_archives(self) -> None:
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)
        proj = studio_db.create_project({"title": "导入定位"})
        ep = proj["episodes"][0]["id"]
        studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "A1", "asset_id": "a1"},
        )
        studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "A2", "asset_id": "a2"},
        )

        from aiohttp import web

        app = web.Application()
        app.router.add_post("/waxa/projects/clips", _projects().project_add_clips)

        async def run() -> None:
            from aiohttp.test_utils import TestClient, TestServer

            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "episode_id": ep,
                        "target_kind": "shot",
                        "asset_ids": ["a3", "a4"],
                        "act": "1",
                        "scene": "SCN 1",
                        "clip": 2,
                    },
                )
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertEqual(len(data["shot_ids"]), 2)
                full = studio_db.get_project_full(proj["id"])
                active = sorted(
                    [
                        s
                        for s in full["shots"]
                        if s["episode_id"] == ep and s["lifecycle"] != "archived"
                    ],
                    key=lambda s: s["timeline_order"],
                )
                self.assertEqual(
                    [s["asset_id"] for s in active],
                    ["a1", "a3", "a4", "a2"],
                )

                archived_resp = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "episode_id": ep,
                        "target_kind": "shot",
                        "asset_ids": ["a5"],
                        "act": 0,
                        "scene": "SCN 1",
                        "clip": 1,
                    },
                )
                self.assertEqual(archived_resp.status, 200)
                full = studio_db.get_project_full(proj["id"])
                archived = [
                    s
                    for s in full["shots"]
                    if s["episode_id"] == ep and s["lifecycle"] == "archived"
                ]
                self.assertEqual([s["asset_id"] for s in archived], ["a5"])
                active = sorted(
                    [
                        s
                        for s in full["shots"]
                        if s["episode_id"] == ep and s["lifecycle"] != "archived"
                    ],
                    key=lambda s: s["timeline_order"],
                )
                self.assertEqual(
                    [s["asset_id"] for s in active],
                    ["a1", "a3", "a4", "a2"],
                )

                bad = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "episode_id": ep,
                        "asset_ids": ["a6"],
                        "clip": "not-a-number",
                    },
                )
                self.assertEqual(bad.status, 400)

        asyncio.run(run())

    def test_project_add_clips_to_selected_empty_episode(self) -> None:
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)
        proj = studio_db.create_project({"title": "指定空单集导入"})
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})["id"]

        from aiohttp import web

        app = web.Application()
        app.router.add_post("/waxa/projects/clips", _projects().project_add_clips)

        async def run() -> None:
            from aiohttp.test_utils import TestClient, TestServer

            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "episode_id": ep2,
                        "target_kind": "shot",
                        "asset_ids": ["a1"],
                    },
                )
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertEqual(data["episode_id"], ep2)

                full = studio_db.get_project_full(proj["id"])
                shots = [s for s in full["shots"] if s["episode_id"] == ep2]
                self.assertEqual(len(shots), 1)
                self.assertEqual(shots[0]["asset_id"], "a1")
                self.assertEqual(shots[0]["act"], "第一幕")
                self.assertEqual(shots[0]["scene"], "SCN 1")

        asyncio.run(run())

    def test_project_clips_studio_asset_episode_scope(self) -> None:
        _create_assets_db(self.assets_db, self.out_dir, self.input_dir)
        proj = studio_db.create_project({"title": "单集资产导入"})
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})["id"]

        from aiohttp import web

        app = web.Application()
        app.router.add_post("/waxa/projects/clips", _projects().project_add_clips)

        async def run() -> None:
            from aiohttp.test_utils import TestClient, TestServer

            async with TestClient(TestServer(app)) as client:
                episode_resp = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "episode_id": ep2,
                        "target_kind": "character",
                        "asset_ids": ["a3"],
                    },
                )
                self.assertEqual(episode_resp.status, 200)
                episode_data = await episode_resp.json()
                self.assertEqual(episode_data["added"], 1)
                self.assertEqual(episode_data["episode_id"], ep2)

                public_resp = await client.post(
                    "/waxa/projects/clips",
                    json={
                        "project_id": proj["id"],
                        "target_kind": "prop",
                        "asset_ids": ["a4"],
                    },
                )
                self.assertEqual(public_resp.status, 200)
                public_data = await public_resp.json()
                self.assertEqual(public_data["episode_id"], "")

                with studio_db.connect() as conn:
                    rows = {
                        row["active_asset_id"]: row["episode_id"]
                        for row in conn.execute(
                            "SELECT active_asset_id, episode_id FROM studio_assets "
                            "WHERE project_id = ? AND lifecycle = 'active'",
                            (proj["id"],),
                        ).fetchall()
                    }
                self.assertEqual(rows.get("a3"), ep2)
                self.assertEqual(rows.get("a4"), "")
                full = studio_db.get_project_full(proj["id"])
                self.assertEqual(full["shots"], [])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
