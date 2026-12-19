"""Offline tests for Waxa Studio v0.8.0: Standalone MediaStore, Documents/Slots, and MCP Server."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[1]
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_v080_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_v080_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(f"waxa_v080_pkg.{module_name}", PACK_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_v080_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
studio_db = _load("studio_db", "studio_db.py")
media_store = _load("media_store", "media_store.py")
studio_nle = _load("studio_nle", "studio_nle.py")
projects = _load("projects", "projects.py")
standalone = _load("standalone", "standalone.py")
mcp_server = _load("mcp_server", "mcp_server.py")

_ENV_KEYS = (
    "WAXA_STUDIO_DB",
    "WAXA_OUTPUT_DIR",
    "WAXA_USER_DIR",
    "WAXA_ASSETS_DB",
    "WAXA_INPUT_DIR",
    "WAXA_AUTH_STATE",
    "WAXA_THUMB_DIR",
    "WAXA_OPERATION_LOG",
    "LOCALAPPDATA",
)


class V080StandaloneAndMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_file = os.path.join(self._tmp.name, "waxa_studio.db")
        self.out_dir = os.path.join(self._tmp.name, "output")
        self.user_dir = os.path.join(self._tmp.name, "user")
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.user_dir, exist_ok=True)
        os.environ.pop("WAXA_ASSETS_DB", None)
        os.environ["WAXA_INPUT_DIR"] = os.path.join(self._tmp.name, "input")
        os.environ["WAXA_AUTH_STATE"] = os.path.join(self.user_dir, "auth.json")
        os.environ["LOCALAPPDATA"] = os.path.join(self._tmp.name, "localappdata")
        os.environ["WAXA_STUDIO_DB"] = self.db_file
        os.environ["WAXA_OUTPUT_DIR"] = self.out_dir
        os.environ["WAXA_USER_DIR"] = self.user_dir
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

    def test_local_media_store_and_standalone_app(self) -> None:
        img = os.path.join(self.out_dir, "novel_art.png")
        aud = os.path.join(self.out_dir, "theme.mp3")
        with open(img, "wb") as fp:
            fp.write(b"png")
        with open(aud, "wb") as fp:
            fp.write(b"mp3")

        reg = media_store.register_local_file(img)
        self.assertTrue(reg["id"].startswith("local_"))
        self.assertEqual(reg["kind"], "image")

        scanned = media_store.scan_local_directory(self.out_dir, kind="audio")
        self.assertEqual(len(scanned), 1)
        self.assertEqual(scanned[0]["name"], "theme.mp3")

        providers = media_store.list_providers()
        self.assertTrue(any(p["id"] == "comfyui" for p in providers))

    def test_register_local_file_prefers_comfy_asset_id(self) -> None:
        img = os.path.join(self.out_dir, "registered_art.png")
        with open(img, "wb") as fp:
            fp.write(b"png")

        original = waxa_common.register_output_file_id
        waxa_common.register_output_file_id = lambda path, mime, tags=None: "uuid-test-123"
        try:
            reg = media_store.register_local_file(img)
        finally:
            waxa_common.register_output_file_id = original

        self.assertEqual(reg["id"], "uuid-test-123")
        local_id = media_store.local_asset_id_for_path(img)
        with studio_db.connect() as conn:
            rows = {
                str(r["asset_id"]): str(r["path"])
                for r in conn.execute("SELECT asset_id, path FROM asset_paths")
            }
        self.assertEqual(rows.get("uuid-test-123"), os.path.abspath(img))
        self.assertEqual(rows.get(local_id), os.path.abspath(img))

    def test_register_local_file_falls_back_to_local_id(self) -> None:
        img = os.path.join(self.out_dir, "fallback_art.png")
        with open(img, "wb") as fp:
            fp.write(b"png")

        original = waxa_common.register_output_file_id
        waxa_common.register_output_file_id = lambda path, mime, tags=None: ""
        try:
            reg = media_store.register_local_file(img)
        finally:
            waxa_common.register_output_file_id = original

        self.assertTrue(reg["id"].startswith("local_"))

        app = standalone.create_standalone_app()
        paths = {r.resource.canonical for r in app.router.routes() if r.resource}
        self.assertIn("/waxa/projects/documents", paths)
        self.assertIn("/waxa/projects/plan", paths)
        self.assertIn("/waxa/providers", paths)

    def test_documents_media_slots_and_optional_promote(self) -> None:
        proj = studio_db.create_project({"title": "连载小说：雪夜"})
        sa = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "林晚", "active_asset_id": "aid_lw"})

        doc = studio_db.create_document(
            proj["id"],
            {"kind": "chapter", "title": "第一章 雪落古宅", "content": "大雪纷飞，林晚推开了朱漆木门。"},
        )
        self.assertTrue(doc["id"].startswith("doc_"))
        slot = studio_db.create_document_slot(
            proj["id"],
            doc["id"],
            {"title": "推门插图", "kind": "image", "prompt": "snowy night opening door", "ref_asset_ids": [sa["id"]]},
        )
        self.assertTrue(slot["id"].startswith("slot_"))

        # Workspace plan sees missing illustration slot even without any episodes!
        wplan = studio_db.get_project_workspace_plan(proj["id"])
        self.assertEqual(len(wplan["missing_document_slots"]), 1)
        self.assertEqual(wplan["missing_document_slots"][0]["slot_id"], slot["id"])
        self.assertEqual(wplan["missing_document_slots"][0]["ref_assets"][0]["name"], "林晚")

        # Fill the slot and verify missing count drops to 0
        self.assertTrue(studio_db.update_document_slot(proj["id"], slot["id"], {"asset_id": "aid_illus1"}))
        wplan2 = studio_db.get_project_workspace_plan(proj["id"])
        self.assertEqual(len(wplan2["missing_document_slots"]), 0)

        # Optional promote to storyboard episode carries asset + refs
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "第一集"})
        promoted = studio_db.promote_document_to_storyboard(proj["id"], doc["id"], ep["id"])
        self.assertTrue(promoted["ok"])
        self.assertEqual(promoted["source"], "slots")
        self.assertEqual(promoted["created_count"], 1)
        self.assertEqual(promoted["shots"][0]["asset_id"], "aid_illus1")
        self.assertEqual(promoted["shots"][0]["asset_refs"], [sa["id"]])

    def test_mcp_server_rpc_end_to_end(self) -> None:
        init_resp = mcp_server.handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "waxa-studio-mcp")

        list_resp = mcp_server.handle_rpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertIn("get_project_workspace_plan", tool_names)
        self.assertIn("fill_document_slot", tool_names)
        self.assertIn("fill_shot_from_file", tool_names)

        proj = studio_db.create_project({"title": "Agent Driven"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "Pilot"})

        # Agent creates a chapter + illustration slot + fills it from a generated file
        doc_res = mcp_server.call_tool(
            "upsert_document",
            {"project_id": proj["id"], "kind": "chapter", "title": "序章", "content": "风起。"},
        )
        slot_res = mcp_server.call_tool(
            "create_document_slot",
            {"project_id": proj["id"], "document_id": doc_res["document"]["id"], "title": "封面图", "kind": "image"},
        )
        gen_img = os.path.join(self.out_dir, "agent_gen.png")
        gen_bgm = os.path.join(self.out_dir, "agent_bgm.mp3")
        with open(gen_img, "wb") as fp:
            fp.write(b"png")
        with open(gen_bgm, "wb") as fp:
            fp.write(b"mp3")

        fill_res = mcp_server.call_tool(
            "fill_document_slot",
            {"project_id": proj["id"], "slot_id": slot_res["slot"]["id"], "file_path": gen_img},
        )
        self.assertTrue(fill_res["ok"])
        self.assertTrue(fill_res["asset_id"].startswith("local_"))

        # Agent fills a storyboard shot and attaches BGM via MCP
        shot_res = mcp_server.call_tool(
            "fill_shot_from_file",
            {"project_id": proj["id"], "episode_id": ep["id"], "act": "1", "scene": "1", "clip": "1", "file_path": gen_img},
        )
        self.assertTrue(shot_res["ok"])

        cue_res = mcp_server.call_tool(
            "attach_audio_cue",
            {"project_id": proj["id"], "episode_id": ep["id"], "scope_type": "episode", "role": "bgm", "file_path": gen_bgm},
        )
        self.assertTrue(cue_res["ok"])

    def test_standalone_routes_assets_html_and_media_thumb(self) -> None:
        import standalone
        import thumbs

        app = standalone.create_standalone_app()
        routes = {
            (r.method, r.resource.canonical): r.handler
            for r in app.router.routes()
            if r.resource is not None
        }
        self.assertIn(("GET", "/waxa"), routes)
        self.assertIn(("GET", "/waxa/assets"), routes)
        self.assertIn(("GET", "/waxa/assets/query"), routes)
        self.assertIn(("GET", "/waxa/assets/stats"), routes)
        self.assertIn(("POST", "/waxa/create/interpret"), routes)
        self.assertIs(routes[("GET", "/waxa/media/thumb")], thumbs.media_thumb)

    def test_standalone_civitai_routes_cover_rooted_and_legacy_api_paths(self) -> None:
        app = standalone.create_standalone_app()
        routes = {
            (r.method, r.resource.canonical)
            for r in app.router.routes()
            if r.resource is not None
        }
        # Current clients call /waxa/civitai/* directly.  A cached older page
        # rewrites it to /api/waxa/civitai/*, so standalone must answer both
        # spellings instead of turning the first settings call into a 404.
        for prefix in ("", "/api"):
            for method, path in (
                ("GET", "/waxa/civitai/settings"),
                ("POST", "/waxa/civitai/settings"),
                ("POST", "/waxa/civitai/whoami"),
                ("POST", "/waxa/civitai/publish"),
            ):
                self.assertIn((method, f"{prefix}{path}"), routes)

    def test_global_inspirations_and_intent_parser(self) -> None:
        parsed_vid = studio_db.interpret_creation_intent("帮我做一个5秒的运镜视频", [{"kind": "image", "name": "ref.png"}])
        self.assertEqual(parsed_vid["intent"], "video")
        parsed_script = studio_db.interpret_creation_intent("写一个三幕短剧分镜脚本")
        self.assertEqual(parsed_script["intent"], "script")

        insp = studio_db.create_inspiration("雨夜古寺概念图", attachments=[{"kind": "image", "name": "temple.png"}])
        self.assertEqual(insp["intent"], "image")
        listed = studio_db.list_inspirations()
        self.assertTrue(any(i["id"] == insp["id"] for i in listed))

        promoted = studio_db.promote_inspiration_to_project(insp["id"], new_project_title="古寺测试")
        self.assertTrue(promoted["ok"])
        self.assertTrue(promoted["project_id"])
        self.assertTrue(studio_db.delete_inspiration(insp["id"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
