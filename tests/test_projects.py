"""Offline tests for Waxa Studio (studio_db + studio_nle + node attach)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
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

pkg = types.ModuleType("waxa_test_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_test_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(
        f"waxa_test_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_test_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
studio_db = _load("studio_db", "studio_db.py")
studio_nle = _load("studio_nle", "studio_nle.py")


class StudioDbTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.old_db = os.environ.get("WAXA_STUDIO_DB")
        os.environ["WAXA_STUDIO_DB"] = os.path.join(self.dir, "waxa_studio.db")
        studio_db._INITIALIZED_PATH = None

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("WAXA_STUDIO_DB", None)
        else:
            os.environ["WAXA_STUDIO_DB"] = self.old_db

    def test_create_project_episodes_shots_and_node_attach(self):
        proj = studio_db.create_project({"title": "寒山一梦"})
        self.assertEqual(proj["title"], "寒山一梦")
        self.assertEqual(len(proj["episodes"]), 1)

        ep_id = proj["episodes"][0]["id"]
        choices = studio_db.list_project_choices()
        self.assertTrue(any(proj["id"] in c for c in choices))
        choice_str = next(c for c in choices if proj["id"] in c)

        # First node save creates a new shot
        res1 = studio_db.attach_asset_from_node(
            choice_str,
            "asset-1",
            target_kind="shot",
            episode_code="EP01",
            target_name="开场远景",
        )
        self.assertTrue(res1["attached"])

        # Second node save with same target_name appends v2!
        res2 = studio_db.attach_asset_from_node(
            choice_str,
            "asset-2",
            target_kind="shot",
            episode_code="EP01",
            target_name="开场远景",
        )
        self.assertEqual(res2["version"], "v2")

        full = studio_db.get_project_full(proj["id"])
        self.assertEqual(len(full["shots"]), 1)
        self.assertEqual(full["shots"][0]["asset_id"], "asset-2")
        self.assertEqual(len(full["shots"][0]["versions"]), 2)

        # Attach character asset
        char_res = studio_db.attach_asset_from_node(
            choice_str,
            "asset-char-1",
            target_kind="character",
            target_name="小吴",
        )
        self.assertTrue(char_res["attached"])
        full2 = studio_db.get_project_full(proj["id"])
        self.assertEqual(len(full2["assets"]), 1)
        self.assertEqual(full2["assets"][0]["name"], "小吴")

        # Export FCP7 XML & EDL & Jianying draft
        fake_vid = os.path.join(self.dir, "clip.mp4")
        with open(fake_vid, "wb") as f:
            f.write(b"fake")
        with mock.patch.object(
            studio_db,
            "resolve_media_map",
            return_value={
                "asset-2": {
                    "id": "asset-2",
                    "name": "clip.mp4",
                    "path": fake_vid,
                    "url": "/view?filename=clip.mp4",
                    "thumb_url": "/waxa/media/thumb?id=asset-2",
                    "kind": "video",
                    "missing": False,
                }
            },
        ), mock.patch.object(waxa_common, "output_dir", return_value=self.dir):
            xml_res = studio_nle.export_fcp7_xmeml(proj["id"], ep_id, fps=24)
            self.assertTrue(xml_res["ok"])
            self.assertTrue(os.path.isfile(xml_res["abs_path"]))

            edl_res = studio_nle.export_cmx3600_edl(proj["id"], ep_id, fps=24)
            self.assertTrue(edl_res["ok"])
            self.assertTrue(os.path.isfile(edl_res["abs_path"]))

            jy_res = studio_nle.export_jianying_draft(proj["id"], ep_id)
            self.assertTrue(jy_res["ok"])
            self.assertTrue(os.path.isdir(jy_res["draft_dir"]))
            draft_json = json.loads(
                Path(jy_res["draft_dir"], "draft_content.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(draft_json["materials"]["videos"]), 1)

    def test_timeline_hierarchy_operations(self):
        proj = studio_db.create_project({"title": "层级时间轴测试"})
        ep_id = proj["episodes"][0]["id"]
        s1 = studio_db.create_shot(proj["id"], ep_id, {"title": "镜头1", "asset_id": "a1"})
        s2 = studio_db.create_shot(proj["id"], ep_id, {"title": "镜头2", "asset_id": "a2"})
        s3 = studio_db.create_shot(proj["id"], ep_id, {"title": "镜头3", "asset_id": "a3"})
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s1["id"]]["act"], "第一幕")
        self.assertEqual(by_id[s1["id"]]["scene"], "SCN 1")

        # Split scene after s1 -> s2, s3 become SCN 2
        studio_db.split_at_shot(proj["id"], ep_id, s1["id"], level="scene")
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s1["id"]]["scene"], "SCN 1")
        self.assertEqual(by_id[s2["id"]]["scene"], "SCN 2")
        self.assertEqual(by_id[s3["id"]]["scene"], "SCN 2")

        # Split act after s2 -> s3 becomes 第二幕 / SCN 1
        studio_db.split_at_shot(proj["id"], ep_id, s2["id"], level="act")
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s3["id"]]["act"], "第二幕")
        self.assertEqual(by_id[s3["id"]]["scene"], "SCN 1")

        # Move s3 to 第一幕 / SCN 1 / clip 1
        studio_db.place_shots(proj["id"], ep_id, [s3["id"]], target_act="第一幕", target_scene="SCN 1", target_clip_pos=1, mode="move")
        full = studio_db.get_project_full(proj["id"])
        ordered = sorted(full["shots"], key=lambda x: x["timeline_order"])
        self.assertEqual([x["id"] for x in ordered], [s3["id"], s1["id"], s2["id"]])
        self.assertEqual(ordered[0]["act"], "第一幕")
        self.assertEqual(ordered[0]["scene"], "SCN 1")

        # Copy s1 to 第二幕 / SCN 1 / clip 1
        studio_db.place_shots(proj["id"], ep_id, [s1["id"]], target_act="第二幕", target_scene="SCN 1", target_clip_pos=1, mode="copy")
        full = studio_db.get_project_full(proj["id"])
        self.assertEqual(len(full["shots"]), 4)

        # Archive s2 and restore
        studio_db.archive_shots_batch(proj["id"], [s2["id"]], archived=True)
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s2["id"]]["lifecycle"], "archived")
        studio_db.archive_shots_batch(proj["id"], [s2["id"]], archived=False)
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s2["id"]]["lifecycle"], "active")

        # Replace asset on s1
        updated = studio_db.replace_shot_asset(proj["id"], s1["id"], "a-replaced")
        self.assertIsNotNone(updated)
        self.assertEqual(updated["asset_id"], "a-replaced")

        # Merge s1 and s2 into one multi-version shot and verify ComfyUI assets DB sync
        import sqlite3
        assets_db = os.path.join(self.dir, "comfy_assets.db")
        con = sqlite3.connect(assets_db)
        con.execute("CREATE TABLE assets (id TEXT PRIMARY KEY, user_metadata TEXT, created_at TEXT)")
        con.execute("INSERT INTO assets VALUES ('a-replaced', '{}', '2026-01-01')")
        con.execute("INSERT INTO assets VALUES ('a2', '{}', '2026-01-02')")
        con.commit()
        con.close()

        with mock.patch.object(waxa_common, "assets_db_path", return_value=assets_db):
            merged = studio_db.merge_shots_to_versions(proj["id"], [s1["id"], s2["id"]])
        self.assertIsNotNone(merged)
        self.assertEqual(merged["shot_id"], s1["id"])
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertNotIn(s2["id"], by_id)
        self.assertGreaterEqual(len(by_id[s1["id"]]["versions"]), 2)

        con = sqlite3.connect(assets_db)
        m1 = json.loads(con.execute("SELECT user_metadata FROM assets WHERE id='a-replaced'").fetchone()[0])
        m2 = json.loads(con.execute("SELECT user_metadata FROM assets WHERE id='a2'").fetchone()[0])
        con.close()
        self.assertEqual(m1["waxa_version"]["set"], m2["waxa_version"]["set"])
        self.assertTrue(m1["waxa_version"]["main"])
        self.assertFalse(m2["waxa_version"]["main"])

    def test_node_save_target_resolution_and_versioning(self):
        proj = studio_db.create_project({"title": "美人无事图卷"})
        ep1 = proj["episodes"][0]
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "雪满空山"})
        choice_str = next(c for c in studio_db.list_node_project_choices() if proj["id"] in c)

        # ep2 was created/updated last -> auto target picks ep2
        s_old = studio_db.create_shot(proj["id"], ep2["id"], {"act": "第一幕", "scene": "SCN 1", "title": "旧镜", "asset_id": "a0"})
        s_arch = studio_db.create_shot(proj["id"], ep2["id"], {"act": "第一幕", "scene": "SCN 1", "title": "归档", "asset_id": "a_arch"})
        studio_db.archive_shots_batch(proj["id"], [s_arch["id"]], archived=True)

        # Leave episode/act/scene/clip blank -> appends after s_old (before archived)
        t1 = studio_db.resolve_node_save_target(choice_str, title="雪夜")
        self.assertTrue(t1["linked"])
        self.assertEqual(t1["episode_id"], ep2["id"])
        self.assertEqual(t1["act_num"], 1)
        self.assertEqual(t1["scene_num"], 1)
        self.assertEqual(t1["clip_num"], 2)
        self.assertEqual(t1["version_num"], 1)
        self.assertEqual(t1["rel_dir"], os.path.join("Projects", "美人无事图卷", "EP02_雪满空山"))
        self.assertEqual(t1["filename_stem"], "Act01_Scn01_Clip002_雪夜_v1")
        studio_db.attach_node_saved_asset(t1, "a1")

        # Exact position Act 1, Scene 1, Clip 2 -> adds v2 to the existing clip
        t2 = studio_db.resolve_node_save_target(
            choice_str,
            episode_choice=f"EP02 · 雪满空山 [{ep2['id']}]",
            act="1",
            scene="1",
            clip="2",
            clip_mode="update",
            title="雪夜",
        )
        self.assertIsNotNone(t2["target_shot_id"])
        self.assertEqual(t2["version_num"], 2)
        self.assertEqual(t2["filename_stem"], "Act01_Scn01_Clip002_雪夜_v2")
        res2 = studio_db.attach_node_saved_asset(t2, "a2")
        self.assertEqual(res2["version"], "v2")

        # Insert mode at Act 1, Scene 1, Clip 1 -> inserts before s_old and shifts existing clips
        t3 = studio_db.resolve_node_save_target(
            choice_str,
            episode_choice=f"EP02 · 雪满空山 [{ep2['id']}]",
            act="1",
            scene="1",
            clip="1",
            clip_mode="insert",
            title="序幕插入",
        )
        self.assertIsNone(t3["target_shot_id"])
        self.assertEqual(t3["insert_before_shot_id"], s_old["id"])
        self.assertEqual(t3["version_num"], 1)
        self.assertEqual(t3["filename_stem"], "Act01_Scn01_Clip001_序幕插入_v1")
        res3 = studio_db.attach_node_saved_asset(t3, "a3")
        full = studio_db.get_project_full(proj["id"])
        ep2_active = [s for s in full["shots"] if s["episode_id"] == ep2["id"] and s["lifecycle"] != "archived"]
        self.assertEqual([s["id"] for s in ep2_active], [res3["shot_id"], s_old["id"], t1["target_shot_id"] or res2["shot_id"]])

        # Verify ep_choices includes both episodes
        ep_choices = studio_db.list_episode_choices(choice_str)
        self.assertIn(studio_db.AUTO_EPISODE_CHOICE, ep_choices)
        self.assertIn(studio_db.NEW_EPISODE_CHOICE, ep_choices)
        self.assertTrue(any(ep2["id"] in c for c in ep_choices))


if __name__ == "__main__":
    unittest.main(verbosity=2)
