"""Regression tests for the second hardening pass (standalone, files, SQLite)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer


PACK_DIR = Path(__file__).resolve().parents[1]
if str(PACK_DIR) not in sys.path:
    sys.path.insert(0, str(PACK_DIR))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_phase2_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_phase2_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(
        f"waxa_phase2_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_phase2_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
waxa_sqlite = _load("waxa_sqlite", "waxa_sqlite.py")
studio_db = _load("studio_db", "studio_db.py")
studio_nle = _load("studio_nle", "studio_nle.py")
media_store = _load("media_store", "media_store.py")
standalone = _load("standalone", "standalone.py")


_ENV_KEYS = (
    "WAXA_STUDIO_DB",
    "WAXA_OUTPUT_DIR",
    "WAXA_USER_DIR",
    "WAXA_ASSETS_DB",
    "WAXA_INPUT_DIR",
    "WAXA_AUTH_STATE",
    "WAXA_OPERATION_LOG",
    "LOCALAPPDATA",
)


class _IsolationMixin:
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self._tmp = tempfile.TemporaryDirectory(prefix="waxa-phase2-")
        self.addCleanup(self._tmp.cleanup)
        base = self._tmp.name
        self.out_dir = os.path.join(base, "output")
        self.user_dir = os.path.join(base, "user")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        os.environ.pop("WAXA_OPERATION_LOG", None)
        os.environ["WAXA_ASSETS_DB"] = os.path.join(self.user_dir, "missing_assets.db")
        os.environ["WAXA_STUDIO_DB"] = os.path.join(base, "waxa_studio.db")
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_INPUT_DIR"] = os.path.join(base, "input")
        os.environ["WAXA_AUTH_STATE"] = os.path.join(self.user_dir, "auth.json")
        os.environ["LOCALAPPDATA"] = os.path.join(base, "localappdata")
        studio_db._INITIALIZED_PATH = None
        media_store.clear_scan_cache()

    def tearDown(self) -> None:
        media_store.clear_scan_cache()
        studio_db._INITIALIZED_PATH = None
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _IsolatedCase(_IsolationMixin, unittest.TestCase):
    pass


class SqliteUriTests(_IsolatedCase):
    def test_special_characters_are_escaped_and_connection_is_readonly(self) -> None:
        weird_name = "comfy #1 100% 中文.db"
        db_file = os.path.join(self._tmp.name, weird_name)
        con = sqlite3.connect(db_file)
        con.execute("create table t (v text)")
        con.execute("insert into t values ('ok')")
        con.commit()
        con.close()

        uri = waxa_sqlite.sqlite_readonly_uri(db_file)
        self.assertIn("%23", uri)
        self.assertIn("%25", uri)
        self.assertIn("%20", uri)
        self.assertTrue(uri.endswith("?mode=ro"))
        # A literal '?' cannot exist in a Windows filename, but the helper
        # also has to encode it for portable paths.
        self.assertIn("%3F", waxa_sqlite.sqlite_readonly_uri(os.path.join(self._tmp.name, "a?b.db")))

        os.environ["WAXA_ASSETS_DB"] = db_file
        ro = waxa_common.open_assets_ro()
        try:
            self.assertEqual(ro.execute("select v from t").fetchone()[0], "ok")
            with self.assertRaises(sqlite3.OperationalError):
                ro.execute("insert into t values ('no')")
        finally:
            ro.close()


class JianyingExportTests(_IsolatedCase):
    def test_filename_sanitizing_and_duplicate_exports_never_overwrite(self) -> None:
        self.assertEqual(studio_nle._safe_export_name("CON"), "_CON")
        self.assertEqual(studio_nle._safe_export_name("LPT1.txt"), "_LPT1.txt")
        self.assertNotIn(
            studio_nle._safe_export_name("a<b>c:d\"e/f\\g|h?i*j. "),
            '<>:"/\\|?*',
        )

        proj = studio_db.create_project({"title": 'Bad<>:"/\\|?* Title. '})
        ep = proj["episodes"][0]
        studio_db.create_shot(
            proj["id"],
            ep["id"],
            {"act": "第一幕", "scene": "SCN 1", "title": "镜头", "asset_id": "aid1"},
        )
        clip = os.path.join(self._tmp.name, "clip.mp4")
        Path(clip).write_bytes(b"fake video")
        jy_root = Path(os.environ["LOCALAPPDATA"]) / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft"
        jy_root.mkdir(parents=True, exist_ok=True)

        media = {
            "aid1": {
                "id": "aid1",
                "name": "clip.mp4",
                "path": clip,
                "kind": "video",
                "missing": False,
            }
        }
        with mock.patch.object(studio_db, "resolve_media_map", return_value=media):
            first = studio_nle.export_jianying_draft(proj["id"], ep["id"])
            self.assertTrue(first["ok"], first)
            first_dir = Path(first["draft_dir"])
            first_bytes = (first_dir / "draft_content.json").read_bytes()
            second = studio_nle.export_jianying_draft(proj["id"], ep["id"])
            self.assertTrue(second["ok"], second)

        second_dir = Path(second["draft_dir"])
        self.assertNotEqual(first_dir, second_dir)
        self.assertEqual((first_dir / "draft_content.json").read_bytes(), first_bytes)
        payload = json.loads((second_dir / "draft_content.json").read_text(encoding="utf-8"))
        self.assertFalse(set('<>:"/\\|?*') & set(payload["name"]))
        self.assertFalse(payload["name"].endswith((" ", ".")))
        self.assertTrue((second_dir / "draft_meta_info.json").is_file())


class StandaloneHardeningTests(_IsolationMixin, unittest.IsolatedAsyncioTestCase):
    async def test_pages_trailing_slashes_routes_and_startup_urls(self) -> None:
        app = standalone.create_standalone_app()
        routes = {
            (route.method, route.resource.canonical)
            for route in app.router.routes()
            if route.resource is not None
        }
        self.assertIn(("POST", "/waxa/organize/preview"), routes)
        self.assertIn(("POST", "/waxa/montage"), routes)
        self.assertIn(("POST", "/waxa/video/stitch"), routes)
        self.assertIn(("GET", "/waxa/projects/"), routes)
        self.assertIn(("GET", "/waxa/assets/"), routes)

        async with TestClient(TestServer(app)) as client:
            root = await client.get("/waxa/", allow_redirects=False)
            self.assertEqual(root.status, 302)
            self.assertEqual(root.headers["Location"], "/waxa")
            projects = await client.get("/waxa/projects/")
            self.assertEqual(projects.status, 200)
            assets = await client.get("/waxa/assets/")
            self.assertEqual(assets.status, 200)

        with mock.patch.object(standalone.waxa_security, "_detect_lan_ip", return_value="192.168.7.155"):
            urls = standalone.startup_urls("0.0.0.0", 8199)
        self.assertEqual(urls["local"], "http://127.0.0.1:8199/waxa")
        self.assertEqual(urls["lan"], "http://192.168.7.155:8199/waxa")
        self.assertEqual(
            standalone.startup_urls("::", 8199)["local"],
            "http://127.0.0.1:8199/waxa",
        )

    async def test_fallback_pagination_stats_cache_and_root_confinement(self) -> None:
        for index in range(1005):
            Path(self.out_dir, f"item_{index:04d}.png").touch()
        outside = os.path.join(self._tmp.name, "outside")
        os.makedirs(outside, exist_ok=True)
        Path(outside, "secret.png").touch()

        media_store.clear_scan_cache()
        with mock.patch.object(
            studio_db,
            "_record_asset_paths",
            wraps=studio_db._record_asset_paths,
        ) as recorded:
            first = media_store.scan_local_media(limit=1)
            second = media_store.scan_local_media(limit=1)
            self.assertEqual(first["total"], 1005)
            self.assertEqual(second["total"], 1005)
            self.assertEqual(recorded.call_count, 1)

        app = standalone.create_standalone_app()
        async with TestClient(TestServer(app)) as client:
            page = await client.get("/waxa/assets/query?limit=10&offset=990")
            self.assertEqual(page.status, 200)
            body = await page.json()
            self.assertEqual(body["total"], 1005)
            self.assertEqual(len(body["assets"]), 10)
            self.assertTrue(body["has_more"])

            tail = await client.get("/waxa/assets/query?limit=10&offset=1000")
            tail_body = await tail.json()
            self.assertEqual(tail_body["total"], 1005)
            self.assertEqual(len(tail_body["assets"]), 5)
            self.assertFalse(tail_body["has_more"])

            stats = await client.get("/waxa/assets/stats")
            self.assertEqual((await stats.json())["total"], 1005)
            bad = await client.get("/waxa/assets/folders?path=..%2Foutside")
            self.assertEqual(bad.status, 400)
            absolute = await client.get(
                "/waxa/assets/folders?path=" + outside.replace("\\", "/")
            )
            self.assertEqual(absolute.status, 400)

        self.assertIsNone(media_store.resolve_local_path(self.out_dir, "../outside"))
        try:
            link = os.path.join(self.out_dir, "escape-link")
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            link = ""
        if link:
            self.assertIsNone(media_store.resolve_local_path(self.out_dir, "escape-link"))


class TransactionRollbackTests(_IsolatedCase):
    def test_reconcile_failure_restores_files_and_database(self) -> None:
        proj = studio_db.create_project({"title": "Rollback Reconcile"})
        ep = proj["episodes"][0]
        loose = os.path.join(self.out_dir, "loose")
        os.makedirs(loose, exist_ok=True)
        src1 = os.path.join(loose, "one.png")
        src2 = os.path.join(loose, "two.png")
        for path in (src1, src2):
            Path(path).write_bytes(b"data")
        shot1 = studio_db.create_shot(
            proj["id"],
            ep["id"],
            {"act": "第一幕", "scene": "SCN 1", "title": "One", "asset_id": "a1"},
        )
        shot2 = studio_db.create_shot(
            proj["id"],
            ep["id"],
            {"act": "第一幕", "scene": "SCN 1", "title": "Two", "asset_id": "a2"},
        )
        media = {
            "a1": {"id": "a1", "path": src1, "kind": "image"},
            "a2": {"id": "a2", "path": src2, "kind": "image"},
        }
        calls = {"n": 0}

        def failing_mover(old: str, new: str, copy_only: bool) -> str:
            calls["n"] += 1
            os.makedirs(os.path.dirname(new), exist_ok=True)
            shutil.move(old, new)
            if calls["n"] == 2:
                raise OSError("disk disconnected after move")
            return "a1"

        with mock.patch.object(
            studio_db, "resolve_media_map", side_effect=lambda ids: {i: media[i] for i in ids if i in media}
        ):
            result = studio_db.reconcile_episode(
                proj["id"],
                ep["id"],
                dry_run=False,
                output_root=self.out_dir,
                asset_resolver=lambda path: "a1" if os.path.abspath(path) == os.path.abspath(src1) else "a2",
                file_mover=failing_mover,
            )

        self.assertTrue(result["executed"]["rolled_back"])
        self.assertEqual(result["executed"]["imported"], 0)
        self.assertEqual(result["executed"]["errors"], ["move two.png: disk disconnected after move"])
        self.assertEqual(result["executed"]["rollback_errors"], [])
        self.assertTrue(os.path.isfile(src1))
        self.assertTrue(os.path.isfile(src2))
        target_dir = os.path.join(self.out_dir, "Projects", "Rollback Reconcile", "EP01_第一集")
        self.assertFalse(Path(target_dir, "Act01_Scn01_Clip001_One_v1.png").exists())
        self.assertFalse(Path(target_dir, "Act01_Scn01_Clip002_Two_v1.png").exists())
        full = studio_db.get_project_full(proj["id"])
        by_id = {shot["id"]: shot for shot in full["shots"]}
        self.assertEqual(by_id[shot1["id"]]["asset_id"], "a1")
        self.assertEqual(by_id[shot2["id"]]["asset_id"], "a2")
        self.assertFalse(any(shot["lifecycle"] == "archived" for shot in full["shots"]))
        log_text = Path(result["log_path"]).read_text(encoding="utf-8")
        self.assertIn('"phase": "rollback"', log_text)

    def test_normalize_failure_rolls_back_temporary_and_final_files(self) -> None:
        proj = studio_db.create_project({"title": "Rollback Normalize"})
        ep = proj["episodes"][0]
        ep_dir = os.path.join(self.out_dir, "Projects", "Rollback Normalize", "EP01_第一集")
        os.makedirs(ep_dir, exist_ok=True)
        srcs = [os.path.join(ep_dir, f"raw_{idx}.png") for idx in range(2)]
        for path in srcs:
            Path(path).write_bytes(b"png")
        studio_db.create_shot(
            proj["id"], ep["id"],
            {"act": "第一幕", "scene": "SCN 1", "title": "Alpha", "asset_id": "a1"},
        )
        studio_db.create_shot(
            proj["id"], ep["id"],
            {"act": "第一幕", "scene": "SCN 1", "title": "Beta", "asset_id": "a2"},
        )
        media = {
            "a1": {"id": "a1", "path": srcs[0], "kind": "image"},
            "a2": {"id": "a2", "path": srcs[1], "kind": "image"},
        }
        calls = {"n": 0}

        def failing_mover(old: str, new: str, copy_only: bool) -> str:
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("rename blocked")
            shutil.move(old, new)
            return ""

        with mock.patch.object(
            studio_db, "resolve_media_map", side_effect=lambda ids: {i: media[i] for i in ids if i in media}
        ):
            result = studio_db.normalize_episode_filenames(
                proj["id"],
                ep["id"],
                dry_run=False,
                output_root=self.out_dir,
                file_mover=failing_mover,
            )

        self.assertTrue(result["executed"]["rolled_back"])
        self.assertEqual(result["executed"]["renamed"], 0)
        self.assertTrue(all(os.path.isfile(path) for path in srcs))
        leftovers = [
            name
            for name in os.listdir(ep_dir)
            if name.startswith("Act") or name.startswith(".__waxa_norm_")
        ]
        self.assertEqual(leftovers, [])
        self.assertIn('"phase": "rollback"', Path(result["log_path"]).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
