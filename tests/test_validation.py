"""S1 regression: local id format whitelist, parent existence checks, and 400/404 mapping.

Covers:
- ``waxa_common`` id helpers (clean_id / is_local_id) truth table.
- DB layer: create_episode / create_shot / create_studio_asset reject missing parents
  with a KeyError code mapped by the route layer to 404.
- DB layer: add_shot_version honours project_id isolation.
- Route layer: malformed local ids return 400; well-formed but missing ids return 404.
"""

from __future__ import annotations

import asyncio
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

PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_validation_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_validation_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(
        f"waxa_validation_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_validation_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
studio_db = _load("studio_db", "studio_db.py")
studio_assets_repo = _load("studio_assets_repo", "studio_assets_repo.py")
studio_documents = _load("studio_documents", "studio_documents.py")
projects = _load("projects", "projects.py")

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


def _async(coro):
    return asyncio.run(coro)


class IdHelperTests(unittest.TestCase):
    def test_clean_id_strips_whitespace_and_none(self):
        self.assertEqual(waxa_common.clean_id(None), "")
        self.assertEqual(waxa_common.clean_id("  proj_ab12cd34  "), "proj_ab12cd34")
        self.assertEqual(waxa_common.clean_id(123), "123")

    def test_is_local_id_truth_table(self):
        valid = [
            "proj_c58b1ef4",
            "ep_ed041ab9",
            "shot_0a1b2c3d",
            "sa_99887766",
            "doc_11223344",
        ]
        for value in valid:
            self.assertTrue(waxa_common.is_local_id(value), f"expected valid: {value}")

        invalid = [
            "",
            None,
            "proj_c58b1ef",          # too few hex chars
            "proj_c58b1ef44",        # too many hex chars
            "PROJ_c58b1ef4",         # uppercase prefix
            "proj-c58b1ef4",         # dash separator
            "proj c58b1ef4",         # space
            "proj_c58b1ef\"",        # quote
            "proj_c58b1ef' or 1=1",  # injection payload
            "proj_" + "a" * 64,      # oversized
            "uuid_12345678-90ab",    # UUID shape, not a local id
        ]
        for value in invalid:
            self.assertFalse(waxa_common.is_local_id(value), f"expected invalid: {value}")

    def test_asset_uuid_is_not_rejected_by_helper(self):
        # ComfyUI asset ids are UUIDs and must stay out of the local-id regex.
        uuid_value = "7f3c2d10-4a6b-4e9d-9c2f-1a2b3c4d5e6f"
        self.assertFalse(waxa_common.is_local_id(uuid_value))


class ParentExistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.out_dir = os.path.join(self.dir, "output")
        self.user_dir = os.path.join(self.dir, "user")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        os.environ.pop("WAXA_ASSETS_DB", None)
        os.environ["WAXA_STUDIO_DB"] = os.path.join(self.dir, "waxa_studio.db")
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_INPUT_DIR"] = os.path.join(self.dir, "input")
        os.environ["WAXA_AUTH_STATE"] = os.path.join(self.user_dir, "auth.json")
        os.environ["LOCALAPPDATA"] = os.path.join(self.dir, "localappdata")
        studio_db._INITIALIZED_PATH = None

    def tearDown(self) -> None:
        studio_db._INITIALIZED_PATH = None
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _project(self):
        return studio_db.create_project({"title": "校验测试项目"})

    def test_create_episode_unknown_project_raises(self):
        with self.assertRaises(KeyError) as ctx:
            studio_db.create_episode("proj_00000000", {"title": "孤儿单集"})
        self.assertEqual(ctx.exception.args[0], "project_not_found")

    def test_create_shot_unknown_project_raises(self):
        with self.assertRaises(KeyError) as ctx:
            studio_db.create_shot("proj_00000000", "ep_00000000", {"title": "孤儿分镜"})
        self.assertEqual(ctx.exception.args[0], "project_not_found")

    def test_create_shot_unknown_episode_raises(self):
        proj = self._project()
        with self.assertRaises(KeyError) as ctx:
            studio_db.create_shot(proj["id"], "ep_00000000", {"title": "无归属分镜"})
        self.assertEqual(ctx.exception.args[0], "episode_not_found")

    def test_create_studio_asset_unknown_project_raises(self):
        with self.assertRaises(KeyError) as ctx:
            studio_assets_repo.create_studio_asset(
                "proj_00000000", {"type": "character", "name": "孤儿设定"}
            )
        self.assertEqual(ctx.exception.args[0], "project_not_found")

    def test_create_studio_asset_unknown_parent_raises(self):
        proj = self._project()
        with self.assertRaises(KeyError) as ctx:
            studio_assets_repo.create_studio_asset(
                proj["id"],
                {"type": "character", "name": "挂接孤儿父级", "parent_id": "sa_00000000"},
            )
        self.assertEqual(ctx.exception.args[0], "studio_asset_not_found")

    def test_create_studio_asset_unknown_episode_raises(self):
        proj = self._project()
        with self.assertRaises(KeyError) as ctx:
            studio_assets_repo.create_studio_asset(
                proj["id"],
                {"type": "character", "name": "挂接孤儿分集", "episode_id": "ep_00000000"},
            )
        self.assertEqual(ctx.exception.args[0], "episode_not_found")

    def test_add_shot_version_isolated_by_project(self):
        proj = self._project()
        episodes = studio_db.list_episode_options(proj["id"])
        ep = episodes[0]
        shot = studio_db.create_shot(proj["id"], ep["id"], {"title": "分镜 A"})
        # Same shot, but a mismatched project_id must not find the row.
        with self.assertRaises(KeyError) as ctx:
            studio_db.add_shot_version(
                shot["id"], "asset-uuid-1", project_id="proj_ffffffff"
            )
        self.assertEqual(ctx.exception.args[0], "shot_not_found")

        # Matching project_id succeeds and records a version.
        version = studio_db.add_shot_version(
            shot["id"], "asset-uuid-1", project_id=proj["id"]
        )
        self.assertTrue(version["id"].startswith("sv_"))

    def test_valid_creation_path_still_works(self):
        proj = self._project()
        episodes = studio_db.list_episode_options(proj["id"])
        ep = episodes[0]
        shot = studio_db.create_shot(proj["id"], ep["id"], {"title": "正常分镜"})
        asset = studio_assets_repo.create_studio_asset(
            proj["id"], {"type": "character", "name": "正常设定", "episode_id": ep["id"]}
        )
        self.assertTrue(shot["id"].startswith("shot_"))
        self.assertTrue(asset["id"].startswith("sa_"))


class CompositionTxTests(ParentExistenceTests):
    """S3: composition writes commit as a single transaction and persist coherently."""

    def _episode(self, proj: dict[str, Any]) -> dict[str, Any]:
        return studio_db.list_episode_options(proj["id"])[0]

    def test_promote_inspiration_new_project_single_tx(self):
        insp = studio_documents.create_inspiration("古寺夜雪", intent="note")
        out = studio_documents.promote_inspiration_to_project(insp["id"], new_project_title="古寺测试")
        self.assertTrue(out["ok"])
        full = studio_db.get_project_full(out["project_id"])
        self.assertEqual(len(full["episodes"]), 1)
        self.assertEqual(len(full["documents"]), 1)
        listed = studio_documents.list_inspirations()
        promoted = next(i for i in listed if i["id"] == insp["id"])
        self.assertEqual(promoted["status"], "promoted")
        self.assertEqual(promoted["project_id"], out["project_id"])

    def test_promote_unknown_inspiration_raises(self):
        with self.assertRaises(KeyError) as ctx:
            studio_documents.promote_inspiration_to_project("insp_00000000")
        self.assertEqual(ctx.exception.args[0], "inspiration_not_found")

    def test_confirm_scanned_cuts_dedup(self):
        proj = self._project()
        ep = self._episode(proj)
        items = [
            {"role": "cut", "title": "成片", "asset_id": "aid-cut-1", "asset_ids": ["aid-cut-1"]},
            {"role": "bgm", "title": "BGM", "asset_id": "aid-bgm-1"},
        ]
        first = studio_db.confirm_scanned_cuts(proj["id"], ep["id"], items)
        self.assertEqual((first["imported_cuts"], first["imported_bgm"]), (1, 1))
        second = studio_db.confirm_scanned_cuts(proj["id"], ep["id"], items)
        self.assertEqual((second["imported_cuts"], second["imported_bgm"]), (0, 0))

    def test_import_script_missing_episode_raises(self):
        proj = self._project()
        md_script = "# 第一幕\n## SCN 1\n- [近景][3.5s] 林晚推门 | prompt: x\n"
        with self.assertRaises(KeyError) as ctx:
            studio_documents.import_storyboard_script(proj["id"], "ep_00000000", md_script)
        self.assertEqual(ctx.exception.args[0], "episode_not_found")

    def test_import_script_creates_shots_and_refs(self):
        proj = self._project()
        ep = self._episode(proj)
        studio_assets_repo.create_studio_asset(proj["id"], {"type": "character", "name": "林晚"})
        md_script = (
            "# 第一幕\n"
            "## SCN 1\n"
            "- [近景][3.5s] 林晚推门 | prompt: pushing door | refs: 林晚\n"
        )
        res = studio_documents.import_storyboard_script(proj["id"], ep["id"], md_script)
        self.assertTrue(res["ok"])
        self.assertEqual(res["created_count"], 1)
        full = studio_db.get_project_full(proj["id"], episode_id=ep["id"])
        self.assertEqual(len([s for s in full["shots"] if s["lifecycle"] != "archived"]), 1)

    def test_attach_node_pad_and_main_shot_single_tx(self):
        proj = self._project()
        ep = self._episode(proj)
        target = {
            "linked": True,
            "project_id": proj["id"],
            "episode_id": ep["id"],
            "act_label": "第一幕",
            "scene_label": "SCN 1",
            "title": "主分镜",
            "description": "主提示词",
            "pad_empty_count": 1,
        }
        out = studio_db.attach_node_saved_asset(target, "aid-main-1")
        self.assertTrue(out["attached"])
        full = studio_db.get_project_full(proj["id"], episode_id=ep["id"])
        active = [s for s in full["shots"] if s["lifecycle"] != "archived"]
        self.assertEqual(len(active), 2)  # 1 pad + 1 main
        main = next(s for s in active if s["id"] == out["shot_id"])
        self.assertEqual(main["asset_id"], "aid-main-1")


class RouteValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.out_dir = os.path.join(self.dir, "output")
        self.user_dir = os.path.join(self.dir, "user")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        os.environ.pop("WAXA_ASSETS_DB", None)
        os.environ["WAXA_STUDIO_DB"] = os.path.join(self.dir, "waxa_studio.db")
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
        os.environ["WAXA_INPUT_DIR"] = os.path.join(self.dir, "input")
        os.environ["WAXA_AUTH_STATE"] = os.path.join(self.user_dir, "auth.json")
        os.environ["LOCALAPPDATA"] = os.path.join(self.dir, "localappdata")
        studio_db._INITIALIZED_PATH = None

    def tearDown(self) -> None:
        studio_db._INITIALIZED_PATH = None
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    @staticmethod
    def _request(query: dict[str, str]):
        return types.SimpleNamespace(query=query)

    def test_project_get_malformed_id_is_400(self):
        for bad in ["proj_bad", "proj c58b1ef4", "proj_c58b1ef\"", "proj_" + "a" * 64]:
            resp = _async(projects.project_get(self._request({"id": bad})))
            self.assertEqual(resp.status, 400, f"expected 400 for {bad!r}")

    def test_project_get_missing_project_is_404(self):
        resp = _async(projects.project_get(self._request({"id": "proj_00000000"})))
        self.assertEqual(resp.status, 404)

    def test_project_summary_malformed_id_is_400(self):
        resp = _async(projects.project_summary(self._request({"id": "proj_bad"})))
        self.assertEqual(resp.status, 400)

    def test_project_summary_missing_project_is_404(self):
        resp = _async(projects.project_summary(self._request({"id": "proj_00000000"})))
        self.assertEqual(resp.status, 404)

    def test_keyerror_response_maps_missing_to_404(self):
        for code in (
            "project_not_found",
            "episode_not_found",
            "shot_not_found",
            "studio_asset_not_found",
            "target_project_not_found",
            "target_episode_not_found",
            "group_not_found",
        ):
            resp = projects._keyerror_response(KeyError(code))
            self.assertEqual(resp.status, 404, code)

    def test_keyerror_response_other_codes_to_400(self):
        resp = projects._keyerror_response(KeyError("some_unexpected_code"))
        self.assertEqual(resp.status, 400)


class AssetHydrationCacheTests(unittest.TestCase):
    """P1: shared batch hydration, sibling/version-set merge, and marker/TTL reuse."""

    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.makedirs(os.path.join(self.dir, "output"), exist_ok=True)
        os.makedirs(os.path.join(self.dir, "user"), exist_ok=True)
        os.environ["WAXA_STUDIO_DB"] = os.path.join(self.dir, "waxa_studio.db")
        os.environ["WAXA_OUTPUT_DIR"] = os.path.join(self.dir, "output")
        os.environ["WAXA_USER_DIR"] = os.path.join(self.dir, "user")
        os.environ["WAXA_INPUT_DIR"] = os.path.join(self.dir, "input")
        os.environ["WAXA_AUTH_STATE"] = os.path.join(self.dir, "auth.json")
        os.environ["LOCALAPPDATA"] = os.path.join(self.dir, "localappdata")
        self.adb = os.path.join(self.dir, "comfyui.db")
        os.environ["WAXA_ASSETS_DB"] = self.adb
        studio_db._INITIALIZED_PATH = None
        studio_db._ASSET_CACHE["marker"] = ""
        studio_db._ASSET_CACHE["records"] = {}
        studio_db._ASSET_CACHE["loaded_at"] = 0.0
        self._build_db()

    def tearDown(self) -> None:
        studio_db._INITIALIZED_PATH = None
        studio_db._ASSET_CACHE["marker"] = ""
        studio_db._ASSET_CACHE["records"] = {}
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _build_db(self) -> None:
        con = sqlite3.connect(self.adb)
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
        shared = os.path.join(self.dir, "shared.png")
        ids = ["lib_v1", "lib_v2", "lib_v3"]
        for idx, aid in enumerate(ids, start=1):
            con.execute(
                "INSERT INTO asset_contents VALUES (?,?,10,?,0)",
                (f"c{idx}", shared, idx),
            )
            meta = json.dumps(
                {
                    "waxa_version": {"set": "set_demo", "index": idx, "main": idx == 2},
                    "waxa_title": "待雪邀饮",
                    "waxa_description": "炉边邀饮",
                },
                ensure_ascii=False,
            )
            con.execute(
                "INSERT INTO assets (id, name, mime_type, content_id, user_metadata, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (aid, f"r{idx}.png", "image/png", f"c{idx}", meta, f"2026-12-16 00:00:0{idx}"),
            )
        for tag in ("output", "EP09", "小吴"):
            con.execute("INSERT INTO asset_tags VALUES ('lib_v1',?, 'manual', 'now')", (tag,))
        con.execute("INSERT INTO asset_tags VALUES ('lib_v2', 'output', 'system', 'now')")
        con.commit()
        con.close()

    def test_version_set_members_and_sibling_attrs(self):
        lib = studio_db.resolve_library_versions(["lib_v2"])
        self.assertEqual(
            {m["asset_id"] for m in lib["lib_v2"]},
            {"lib_v1", "lib_v2", "lib_v3"},
        )
        attrs = studio_db.get_asset_attrs_map(["lib_v2"])
        self.assertEqual(attrs["lib_v2"]["title"], "待雪邀饮")
        self.assertEqual(attrs["lib_v2"]["description"], "炉边邀饮")
        self.assertIn("EP09", attrs["lib_v2"]["tags"])
        self.assertIn("小吴", attrs["lib_v2"]["tags"])

    def test_warm_cache_opens_no_new_connection(self):
        original_open = studio_db._open_assets_ro
        calls = {"n": 0}

        def counting_open():
            calls["n"] += 1
            return original_open()

        with mock.patch.object(studio_db, "_open_assets_ro", side_effect=counting_open):
            studio_db.resolve_library_versions(["lib_v1"])
            first = calls["n"]
            self.assertGreaterEqual(first, 1)
            studio_db.get_asset_attrs_map(["lib_v2"])
            self.assertEqual(calls["n"], first, "warm cache must not reopen the asset library")

    def test_ttl_expiry_reloads(self):
        studio_db.resolve_library_versions(["lib_v1"])
        studio_db._ASSET_CACHE["loaded_at"] -= 40.0
        original_open = studio_db._open_assets_ro
        calls = {"n": 0}

        def counting_open():
            calls["n"] += 1
            return original_open()

        with mock.patch.object(studio_db, "_open_assets_ro", side_effect=counting_open):
            studio_db.get_asset_attrs_map(["lib_v3"])
            self.assertGreaterEqual(calls["n"], 1, "expired cache must reload from the library")


if __name__ == "__main__":
    unittest.main()
