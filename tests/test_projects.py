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


class StudioDbTests(unittest.TestCase):
    def setUp(self):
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

    def tearDown(self):
        studio_db._INITIALIZED_PATH = None
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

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

    def test_node_save_sparse_clip_padding_and_empty_slot_fill(self) -> None:
        proj = studio_db.create_project({"title": "Sparse Test"})
        ep1 = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})
        choice_str = f"Sparse Test [{proj['id']}]"
        ep_choice = f"EP01 · First [{ep1['id']}]"

        # Save directly to Act 1, Scn 5, Clip 9 on an empty scene -> pads Clip 1..8 as empty shots
        t_sparse = studio_db.resolve_node_save_target(
            choice_str,
            episode_choice=ep_choice,
            act="1",
            scene="5",
            clip="9",
            clip_mode="update",
            title="第九镜",
        )
        self.assertEqual(t_sparse["clip_num"], 9)
        self.assertEqual(t_sparse["pad_empty_count"], 8)
        self.assertEqual(t_sparse["pad_empty_scenes"], ["SCN 1", "SCN 2", "SCN 3", "SCN 4"])
        self.assertEqual(t_sparse["version_num"], 1)
        self.assertEqual(t_sparse["filename_stem"], "Act01_Scn05_Clip009_第九镜_v1")
        res_sparse = studio_db.attach_node_saved_asset(t_sparse, "asset_c9")
        self.assertEqual(res_sparse["version"], "v1")

        full = studio_db.get_project_full(proj["id"])
        for scn_n in range(1, 5):
            pad_scn = [s for s in full["shots"] if s["episode_id"] == ep1["id"] and s["scene"] == f"SCN {scn_n}"]
            self.assertEqual(len(pad_scn), 1)
            self.assertEqual(pad_scn[0]["title"], "空镜")
            self.assertEqual(pad_scn[0]["asset_id"], "")
        scn5_shots = [s for s in full["shots"] if s["episode_id"] == ep1["id"] and s["scene"] == "SCN 5"]
        self.assertEqual(len(scn5_shots), 9)
        for i in range(8):
            self.assertEqual(scn5_shots[i]["title"], "空镜")
            self.assertEqual(scn5_shots[i]["asset_id"], "")
            self.assertEqual(len(scn5_shots[i]["versions"]), 0)
        self.assertEqual(scn5_shots[8]["title"], "第九镜")
        self.assertEqual(scn5_shots[8]["asset_id"], "asset_c9")
        self.assertEqual(len(scn5_shots[8]["versions"]), 1)

        # Fill empty placeholder Clip 3 in update mode -> becomes v1 and updates title
        t_fill = studio_db.resolve_node_save_target(
            choice_str,
            episode_choice=ep_choice,
            act="1",
            scene="5",
            clip="3",
            clip_mode="update",
            title="补拍第三镜",
        )
        self.assertEqual(t_fill["target_shot_id"], scn5_shots[2]["id"])
        self.assertEqual(t_fill["version_num"], 1)
        self.assertEqual(t_fill["filename_stem"], "Act01_Scn05_Clip003_补拍第三镜_v1")
        res_fill = studio_db.attach_node_saved_asset(t_fill, "asset_c3")
        self.assertEqual(res_fill["version"], "v1")

        # Update Clip 9 -> becomes v2
        t_v2 = studio_db.resolve_node_save_target(
            choice_str,
            episode_choice=ep_choice,
            act="1",
            scene="5",
            clip="9",
            clip_mode="update",
            title="第九镜",
        )
        self.assertEqual(t_v2["target_shot_id"], scn5_shots[8]["id"])
        self.assertEqual(t_v2["version_num"], 2)
        self.assertEqual(t_v2["filename_stem"], "Act01_Scn05_Clip009_第九镜_v2")
        res_v2 = studio_db.attach_node_saved_asset(t_v2, "asset_c9_v2")
        self.assertEqual(res_v2["version"], "v2")

        full_after = studio_db.get_project_full(proj["id"])
        scn5_after = [s for s in full_after["shots"] if s["episode_id"] == ep1["id"] and s["scene"] == "SCN 5"]
        self.assertEqual(len(scn5_after), 9)
        self.assertEqual(scn5_after[2]["title"], "补拍第三镜")
        self.assertEqual(scn5_after[2]["asset_id"], "asset_c3")
        self.assertEqual([v["version"] for v in scn5_after[2]["versions"]], ["v1"])
        self.assertEqual({v["version"] for v in scn5_after[8]["versions"]}, {"v1", "v2"})

    def test_sync_episode_from_directory(self) -> None:
        self.assertEqual(
            studio_db.parse_project_clip_filename("act01_scn02_clip03_风起_v2.png"),
            {"act_num": 1, "scene_num": 2, "clip_num": 3, "title": "风起", "version_num": 2},
        )
        self.assertEqual(
            studio_db.parse_project_clip_filename("Act02_Scn01_Clip005_v1_1.mp4"),
            {"act_num": 2, "scene_num": 1, "clip_num": 5, "title": "", "version_num": 1},
        )
        self.assertIsNone(studio_db.parse_project_clip_filename("random_image.png"))

        proj = studio_db.create_project({"title": "Sync Demo"})
        ep1 = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "雪满空山"})

        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out_root = os.path.join(tmp, "output")
            ep_dir = os.path.join(out_root, "Projects", "Sync Demo", "EP01_雪满空山")
            os.makedirs(ep_dir, exist_ok=True)
            files = {
                "act01_scn02_clip03_风起_v1.png": "aid_c3_v1",
                "act01_scn02_clip03_风起_v2.png": "aid_c3_v2",
                "act01_scn02_clip01_v1.mp4": "aid_c1_v1",
                "ignored_misc.png": "aid_ignored",
            }
            for fname in files:
                with open(os.path.join(ep_dir, fname), "wb") as fp:
                    fp.write(b"x")

            resolver = lambda p: files.get(os.path.basename(p), "")
            res = studio_db.sync_episode_from_directory(
                proj["id"], ep1["id"], output_root=out_root, asset_resolver=resolver
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["scanned"], 3)
            self.assertEqual(res["imported"], 3)
            self.assertEqual(res["skipped_unmatched"], 1)

            full = studio_db.get_project_full(proj["id"])
            scn2 = [s for s in full["shots"] if s["episode_id"] == ep1["id"] and s["scene"] == "SCN 2"]
            self.assertEqual(len(scn2), 3)
            self.assertEqual(scn2[0]["asset_id"], "aid_c1_v1")
            self.assertEqual(scn2[1]["title"], "空镜")
            self.assertEqual(scn2[1]["asset_id"], "")
            self.assertEqual(scn2[2]["title"], "风起")
            self.assertEqual({v["asset_id"] for v in scn2[2]["versions"]}, {"aid_c3_v1", "aid_c3_v2"})

            # Re-running sync is idempotent
            res2 = studio_db.sync_episode_from_directory(
                proj["id"], ep1["id"], output_root=out_root, asset_resolver=resolver
            )
            self.assertEqual(res2["imported"], 0)
            self.assertEqual(res2["skipped_existing"], 3)

    def test_reconcile_episode_preview_shared_protection_and_execute(self) -> None:
        import shutil
        import tempfile
        from unittest import mock

        proj1 = studio_db.create_project({"title": "Reconcile P1"})
        ep1 = studio_db.create_episode(proj1["id"], {"code": "EP01", "title": "First"})
        proj2 = studio_db.create_project({"title": "Reconcile P2"})
        ep2 = studio_db.create_episode(proj2["id"], {"code": "EP01", "title": "Other"})

        with tempfile.TemporaryDirectory() as tmp:
            out_root = os.path.join(tmp, "output")
            loose_dir = os.path.join(out_root, "loose")
            ep_dir = os.path.join(out_root, "Projects", "Reconcile P1", "EP01_First")
            os.makedirs(loose_dir, exist_ok=True)
            os.makedirs(ep_dir, exist_ok=True)

            excl_src = os.path.join(loose_dir, "excl_raw.png")
            shared_src = os.path.join(loose_dir, "shared_raw.png")
            imp_src = os.path.join(ep_dir, "act01_scn01_clip03_新镜_v1.png")
            arc_src = os.path.join(ep_dir, "stray_draft.png")
            for p in (excl_src, shared_src, imp_src, arc_src):
                with open(p, "wb") as fp:
                    fp.write(b"data")

            path_to_aid = {
                os.path.abspath(excl_src): "aid_excl",
                os.path.abspath(shared_src): "aid_shared",
                os.path.abspath(imp_src): "aid_imp",
                os.path.abspath(arc_src): "aid_arc",
            }
            aid_to_media = {
                "aid_excl": {"id": "aid_excl", "path": excl_src, "kind": "image"},
                "aid_shared": {"id": "aid_shared", "path": shared_src, "kind": "image"},
            }

            # Attach exclusive + shared shots to proj1 ep1, and shared shot to proj2 ep2
            studio_db.create_shot(proj1["id"], ep1["id"], {"act": "第一幕", "scene": "SCN 1", "title": "独享", "asset_id": "aid_excl"})
            shared_shot_p1 = studio_db.create_shot(proj1["id"], ep1["id"], {"act": "第一幕", "scene": "SCN 1", "title": "共享", "asset_id": "aid_shared"})
            studio_db.create_shot(proj2["id"], ep2["id"], {"act": "第一幕", "scene": "SCN 1", "title": "别处引用", "asset_id": "aid_shared"})

            def fake_resolver(p: str) -> str:
                return path_to_aid.get(os.path.abspath(p), "")

            def fake_mover(old_p: str, new_p: str, copy_only: bool) -> str:
                os.makedirs(os.path.dirname(new_p), exist_ok=True)
                if copy_only:
                    shutil.copy2(old_p, new_p)
                    new_aid = "aid_shared_copy"
                    path_to_aid[os.path.abspath(new_p)] = new_aid
                    aid_to_media[new_aid] = {"id": new_aid, "path": new_p, "kind": "image"}
                    return new_aid
                shutil.move(old_p, new_p)
                old_aid = path_to_aid.pop(os.path.abspath(old_p), "aid_excl")
                path_to_aid[os.path.abspath(new_p)] = old_aid
                aid_to_media[old_aid] = {"id": old_aid, "path": new_p, "kind": "image"}
                return old_aid

            with mock.patch.object(studio_db, "resolve_media_map", side_effect=lambda ids: {i: aid_to_media[i] for i in ids if i in aid_to_media}):
                preview = studio_db.reconcile_episode(
                    proj1["id"], ep1["id"], dry_run=True, copy_shared=False, output_root=out_root, asset_resolver=fake_resolver
                )
                self.assertEqual(preview["summary"]["import_count"], 1)
                self.assertEqual(preview["summary"]["migrate_count"], 1)
                self.assertEqual(preview["summary"]["shared_skip_count"], 1)
                self.assertEqual(preview["summary"]["archive_count"], 1)

                # Execute with copy_shared=True
                executed = studio_db.reconcile_episode(
                    proj1["id"],
                    ep1["id"],
                    dry_run=False,
                    copy_shared=True,
                    output_root=out_root,
                    asset_resolver=fake_resolver,
                    file_mover=fake_mover,
                )
                self.assertEqual(executed["executed"]["imported"], 1)
                self.assertEqual(executed["executed"]["migrated"], 1)
                self.assertEqual(executed["executed"]["copied"], 1)
                self.assertEqual(executed["executed"]["archived"], 1)
                self.assertEqual(executed["executed"]["errors"], [])

                # Original exclusive moved; original shared still exists
                self.assertFalse(os.path.exists(excl_src))
                self.assertTrue(os.path.exists(shared_src))
                self.assertTrue(os.path.isfile(os.path.join(ep_dir, "Act01_Scn01_Clip001_独享_v1.png")))
                self.assertTrue(os.path.isfile(os.path.join(ep_dir, "Act01_Scn01_Clip002_共享_v1.png")))

                # proj1 shared shot now points to copied asset_id
                full1 = studio_db.get_project_full(proj1["id"])
                p1_shared = next(s for s in full1["shots"] if s["id"] == shared_shot_p1["id"])
                self.assertEqual(p1_shared["asset_id"], "aid_shared_copy")
                archived_shots = [s for s in full1["shots"] if s["episode_id"] == ep1["id"] and s["lifecycle"] == "archived"]
                self.assertEqual(len(archived_shots), 1)
                self.assertEqual(archived_shots[0]["asset_id"], "aid_arc")

                # Second preview should show everything is already reconciled
                preview2 = studio_db.reconcile_episode(
                    proj1["id"], ep1["id"], dry_run=True, copy_shared=False, output_root=out_root, asset_resolver=fake_resolver
                )
                self.assertEqual(preview2["summary"]["import_count"], 0)
                self.assertEqual(preview2["summary"]["migrate_count"], 0)
                self.assertEqual(preview2["summary"]["archive_count"], 0)

    def test_projects_for_asset_resolves_pruned_sibling_via_asset_paths(self) -> None:
        import sqlite3
        import tempfile
        from unittest import mock

        proj = studio_db.create_project({"title": "Pruned Link"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})
        studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "V1", "asset_id": "aid_old_pruned"})

        with tempfile.TemporaryDirectory() as tmp:
            media_path = os.path.join(tmp, "Act01_Scn01_Clip001_V1_v1.mp4")
            with open(media_path, "wb") as fp:
                fp.write(b"v")

            # Record old asset_id -> path before ComfyUI prunes it
            studio_db._record_asset_paths({"aid_old_pruned": media_path})

            # Create a mock ComfyUI assets DB that only has the new re-seeded asset_id
            comfy_db = os.path.join(tmp, "comfyui.db")
            con = sqlite3.connect(comfy_db)
            con.executescript(
                "create table asset_contents (id text primary key, path text, is_missing integer default 0);"
                "create table assets (id text primary key, content_id text, name text, created_at text, user_metadata text);"
            )
            con.execute("insert into asset_contents values ('c_new', ?, 0)", (media_path,))
            con.execute("insert into assets values ('aid_new_live', 'c_new', 'clip.mp4', '2026-12-14', null)")
            con.commit()
            con.close()

            with mock.patch.object(studio_db._common(), "assets_db_path", return_value=comfy_db):
                projs = studio_db.projects_for_asset("aid_new_live")
                self.assertEqual(len(projs), 1)
                self.assertEqual(projs[0]["id"], proj["id"])

    def test_studio_asset_versions_merge_cut_delete_and_prompt_refs(self) -> None:
        proj = studio_db.create_project({"title": "Asset Suite"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})
        sa1 = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "小吴", "active_asset_id": "a_wu1"})
        sa2 = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "小吴战损", "active_asset_id": "a_wu2"})
        sa3 = studio_db.create_studio_asset(proj["id"], {"type": "bgm", "name": "雪夜笛声", "active_asset_id": "a_bgm1"})

        # Update metadata
        self.assertTrue(studio_db.update_studio_asset(proj["id"], sa1["id"], {"summary": "主角", "appearance_prompt": "Song robe"}))
        # Merge sa2 into sa1
        merged = studio_db.merge_studio_assets(proj["id"], [sa1["id"], sa2["id"]], name="小吴全集")
        self.assertEqual(merged["id"], sa1["id"])
        self.assertEqual(merged["versions"], 2)

        full = studio_db.get_project_full(proj["id"])
        merged_item = next(a for a in full["assets"] if a["id"] == sa1["id"])
        self.assertEqual(merged_item["name"], "小吴全集")
        self.assertEqual(len(merged_item["versions"]), 2)

        # Remove one version
        v2_id = next(v["id"] for v in merged_item["versions"] if v["asset_id"] == "a_wu2")
        self.assertTrue(studio_db.remove_studio_asset_version(proj["id"], sa1["id"], v2_id))

        # Choices & prompt ref extraction
        choices = studio_db.list_studio_asset_choices(f"[{proj['id']}]")
        self.assertTrue(any(sa1["id"] in c for c in choices))
        self.assertTrue(any(sa3["id"] in c for c in choices))

        prompt_graph = {
            "1": {"class_type": "WaxaLoadProjectAsset", "inputs": {"asset": f"角色 · 小吴全集 [{sa1['id']}]"}},
            "2": {"class_type": "WaxaLoadProjectAsset", "inputs": {"studio_asset_id": sa3["id"]}},
        }
        refs = studio_db.extract_project_asset_refs_from_prompt(prompt_graph, proj["id"])
        self.assertEqual(refs, [sa1["id"], sa3["id"]])

        target = studio_db.resolve_node_save_target(f"[{proj['id']}]", episode_choice=f"[{ep['id']}]")
        attached = studio_db.attach_node_saved_asset(target, "a_vid1", asset_refs=refs)
        full2 = studio_db.get_project_full(proj["id"])
        shot = next(s for s in full2["shots"] if s["id"] == attached["shot_id"])
        self.assertEqual(shot["asset_refs"], [sa1["id"], sa3["id"]])

        # Record & delete cut
        cut = studio_db.record_cut(proj["id"], ep["id"], "EP01 Cut", "a_cut1", 12.5)
        self.assertTrue(studio_db.delete_cut(proj["id"], cut["id"]))
        full3 = studio_db.get_project_full(proj["id"])
        self.assertEqual(full3["cuts"], [])

    def test_create_studio_asset_imports_library_version_set(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            adb = os.path.join(tmp, "assets.db")
            media_paths = []
            for idx in range(1, 4):
                path = os.path.join(tmp, f"take_{idx}.png")
                with open(path, "wb") as fp:
                    fp.write(b"png")
                media_paths.append(path)

            con = sqlite3.connect(adb)
            con.executescript(
                """
                CREATE TABLE asset_contents (id TEXT PRIMARY KEY, path TEXT, size_bytes INTEGER, mtime_ns INTEGER, is_missing INTEGER DEFAULT 0);
                CREATE TABLE assets (id TEXT PRIMARY KEY, name TEXT, mime_type TEXT, content_id TEXT, user_metadata TEXT, created_at TEXT);
                """
            )
            for idx, (aid, path) in enumerate(zip(["lib_v1", "lib_v2", "lib_v3"], media_paths), start=1):
                con.execute("INSERT INTO asset_contents VALUES (?, ?, 10, ?, 0)", (f"c{idx}", path, idx))
                meta = json.dumps(
                    {"waxa_version": {"set": "set_demo", "index": idx, "main": idx == 2}},
                    ensure_ascii=False,
                )
                con.execute(
                    "INSERT INTO assets (id, name, mime_type, content_id, user_metadata, created_at) VALUES (?, ?, 'image/png', ?, ?, ?)",
                    (aid, f"角色_v{idx}.png", f"c{idx}", meta, f"2026-12-16T00:00:0{idx}"),
                )
            con.commit()
            con.close()

            prev_env = os.environ.get("WAXA_ASSETS_DB")
            os.environ["WAXA_ASSETS_DB"] = adb
            try:
                proj = studio_db.create_project({"title": "版本合集导入"})
                sa = studio_db.create_studio_asset(
                    proj["id"],
                    {"type": "poster", "name": "主视觉", "active_asset_id": "lib_v2"},
                )
                full = studio_db.get_project_full(proj["id"])
                item = next(a for a in full["assets"] if a["id"] == sa["id"])
                self.assertEqual(item["type"], "poster")
                self.assertEqual(item["active_asset_id"], "lib_v2")
                # Backend returns newest-first; the UI reverses to v1..vN in set order.
                self.assertEqual([v["version"] for v in reversed(item["versions"])], ["v1", "v2", "v3"])
                self.assertEqual(
                    [v["asset_id"] for v in reversed(item["versions"])],
                    ["lib_v1", "lib_v2", "lib_v3"],
                )
                self.assertEqual(
                    {v["asset_id"] for v in item["library_versions"]},
                    {"lib_v1", "lib_v2", "lib_v3"},
                )
                self.assertEqual(studio_db._STUDIO_TYPE_LABELS["poster"], "海报")
                self.assertEqual(studio_db._STUDIO_TYPE_LABELS["storyboard_ref"], "分镜参考")
                self.assertEqual(studio_db._STUDIO_TYPE_LABELS["style_ref"], "风格参考")

                # Removing the active middle take promotes the highest remaining version.
                v2_id = next(v["id"] for v in item["versions"] if v["asset_id"] == "lib_v2")
                self.assertTrue(studio_db.remove_studio_asset_version(proj["id"], sa["id"], v2_id))
                after_remove = next(
                    a for a in studio_db.get_project_full(proj["id"])["assets"] if a["id"] == sa["id"]
                )
                self.assertEqual(after_remove["active_asset_id"], "lib_v3")

                # Legacy/single-row project assets still expose library siblings for viewing/activation.
                legacy = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "旧资产"})
                with studio_db.connect() as conn:
                    conn.execute(
                        "UPDATE studio_assets SET active_asset_id = ? WHERE id = ?",
                        ("lib_v1", legacy["id"]),
                    )
                    conn.execute(
                        "INSERT INTO studio_asset_versions (id, studio_asset_id, state_label, version, asset_id, notes, created_at) "
                        "VALUES ('sav_legacy', ?, '默认', 'v1', ?, '', '2026-12-16 00:00:00')",
                        (legacy["id"], "lib_v1"),
                    )
                full2 = studio_db.get_project_full(proj["id"])
                legacy_item = next(a for a in full2["assets"] if a["id"] == legacy["id"])
                self.assertEqual(len(legacy_item["versions"]), 1)
                self.assertEqual(
                    {v["asset_id"] for v in legacy_item["library_versions"]},
                    {"lib_v1", "lib_v2", "lib_v3"},
                )
            finally:
                if prev_env is None:
                    os.environ.pop("WAXA_ASSETS_DB", None)
                else:
                    os.environ["WAXA_ASSETS_DB"] = prev_env

    def test_new_asset_categories_attach_as_studio_assets(self) -> None:
        proj = studio_db.create_project({"title": "新分类"})
        choice = f"[{proj['id']}]"
        for kind in ("poster", "storyboard_ref", "style_ref"):
            res = studio_db.attach_asset_from_node(
                choice,
                f"asset_{kind}",
                target_kind=kind,
                target_name=f"{kind}资产",
            )
            self.assertTrue(res["attached"])
            self.assertEqual(res["kind"], kind)
        full = studio_db.get_project_full(proj["id"])
        self.assertEqual({a["type"] for a in full["assets"]}, {"poster", "storyboard_ref", "style_ref"})
        self.assertEqual(full["shots"], [])

    def test_style_category_removed_and_legacy_style_migrates_to_style_ref(self) -> None:
        # "风格·其他" must no longer be exposed as a category.
        self.assertNotIn("style", studio_db._STUDIO_TYPE_LABELS)
        self.assertEqual(studio_db._STUDIO_TYPE_LABELS["style_ref"], "风格参考")

        proj = studio_db.create_project({"title": "风格分类合并"})
        choice = f"[{proj['id']}]"

        # Legacy "style" written through create/update/attach is stored as style_ref.
        created = studio_db.create_studio_asset(proj["id"], {"type": "style", "name": "旧风格"})
        self.assertEqual(created["type"], "style_ref")
        moved = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "可改风格"})
        self.assertTrue(
            studio_db.update_studio_asset(proj["id"], moved["id"], {"type": "style", "name": "已合并"})
        )
        after_update = next(
            a for a in studio_db.get_project_full(proj["id"])["assets"] if a["id"] == moved["id"]
        )
        self.assertEqual(after_update["type"], "style_ref")

        attached = studio_db.attach_asset_from_node(
            choice, "asset_legacy_style", target_kind="style", target_name="节点旧风格"
        )
        self.assertTrue(attached["attached"])
        self.assertEqual(attached["kind"], "style_ref")

        # Pre-existing rows still classified as "style" normalize on read and migrate on init.
        with studio_db.connect() as conn:
            conn.execute(
                "INSERT INTO studio_assets (id, project_id, type, name, active_asset_id, created_at, updated_at) "
                "VALUES ('sa_legacy_style', ?, 'style', '历史风格', '', '2026-12-16 00:00:00', '2026-12-16 00:00:00')",
                (proj["id"],),
            )
        structured = studio_db.list_studio_assets_structured(choice)
        legacy = next(a for a in structured if a["id"] == "sa_legacy_style")
        self.assertEqual(legacy["type"], "style_ref")
        self.assertEqual(legacy["type_label"], "风格参考")
        choices = studio_db.list_studio_asset_choices(choice)
        self.assertTrue(all("风格·其他" not in c for c in choices))
        self.assertTrue(any("风格参考 · 历史风格" in c for c in choices))

        studio_db._INITIALIZED_PATH = None
        studio_db.ensure_init()
        with studio_db.connect() as conn:
            row = conn.execute(
                "SELECT type FROM studio_assets WHERE id = 'sa_legacy_style'"
            ).fetchone()
        self.assertEqual(row["type"], "style_ref")

    def test_episode_cuts_reserve_and_directory_scan(self) -> None:
        import tempfile

        self.assertEqual(studio_db.parse_cut_filename("v1.mp4"), {"version": 1, "note": ""})
        self.assertEqual(
            studio_db.parse_cut_filename("v3_抖音古风bgm版.mp4"),
            {"version": 3, "note": "抖音古风bgm版"},
        )
        self.assertIsNone(studio_db.parse_cut_filename("preview_raw.mp4"))

        proj = studio_db.create_project({"title": "Cuts Demo"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "Second"})

        with tempfile.TemporaryDirectory() as tmp:
            out_root = os.path.join(tmp, "output")
            p1, fn1, sub1, title1 = studio_db.reserve_episode_cut_path(proj["id"], ep["id"], output_root=out_root)
            self.assertEqual(fn1, "v1.mp4")
            self.assertEqual(sub1, "Projects/Cuts Demo/EP02_Second/Cuts")
            self.assertEqual(title1, "EP02 · v1")
            self.assertTrue(os.path.isfile(p1))

            p2, fn2, _sub2, title2 = studio_db.reserve_episode_cut_path(
                proj["id"], ep["id"], note="抖音古风bgm版", output_root=out_root
            )
            self.assertEqual(fn2, "v2_抖音古风bgm版.mp4")
            self.assertEqual(title2, "EP02 · v2_抖音古风bgm版")
            self.assertTrue(os.path.isfile(p2))

            # Scan Cuts directory (idempotent)
            aids = {os.path.abspath(p1): "aid_cut1", os.path.abspath(p2): "aid_cut2"}
            res = studio_db.sync_project_cuts_from_directory(
                proj["id"], output_root=out_root, asset_resolver=lambda p: aids.get(os.path.abspath(p), "")
            )
            self.assertEqual(res["scanned"], 2)
            self.assertEqual(res["imported"], 2)

            res2 = studio_db.sync_project_cuts_from_directory(
                proj["id"], output_root=out_root, asset_resolver=lambda p: aids.get(os.path.abspath(p), "")
            )
            self.assertEqual(res2["imported"], 0)
            self.assertEqual(res2["skipped_existing"], 2)

    def test_place_shots_activates_archived_shot_on_move(self) -> None:
        proj = studio_db.create_project({"title": "Archive Move"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})
        s1 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "A1", "asset_id": "a1"})
        s2 = studio_db.create_shot(proj["id"], ep["id"], {"act": "已归档", "scene": "目录扫描", "title": "Arch", "asset_id": "a2"})
        studio_db.archive_shots_batch(proj["id"], [s2["id"]], archived=True)

        moved = studio_db.place_shots(proj["id"], ep["id"], [s2["id"]], "第一幕", "SCN 1", 1, mode="move")
        self.assertEqual(moved, 1)

        full = studio_db.get_project_full(proj["id"])
        active = [s for s in full["shots"] if s["episode_id"] == ep["id"] and s["lifecycle"] != "archived"]
        self.assertEqual([s["id"] for s in active], [s2["id"], s1["id"]])
        self.assertEqual(active[0]["scene"], "SCN 1")

    def test_place_shots_act_zero_archives_and_restores(self) -> None:
        proj = studio_db.create_project({"title": "ACT 0 归档"})
        ep = proj["episodes"][0]["id"]
        s1 = studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "A", "asset_id": "a1"},
        )
        s2 = studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "B", "asset_id": "a2"},
        )
        s3 = studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "C", "asset_id": "a3"},
        )
        studio_db.add_shot_version(s2["id"], "a2-v2", feedback="第二版")

        # ACT 0 is an alias for the archive slot and keeps the original
        # ACT/SCN metadata so a later move can put the shot back.
        moved = studio_db.place_shots(
            proj["id"], ep, [s2["id"]], "0", "SCN 1", 1, mode="move"
        )
        self.assertEqual(moved, 1)
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s2["id"]]["lifecycle"], "archived")
        self.assertEqual(by_id[s2["id"]]["act"], "第一幕")
        active = sorted(
            [s for s in full["shots"] if s["lifecycle"] != "archived"],
            key=lambda s: s["timeline_order"],
        )
        self.assertEqual([s["id"] for s in active], [s1["id"], s3["id"]])
        self.assertGreater(
            by_id[s2["id"]]["timeline_order"],
            max(s["timeline_order"] for s in active),
        )
        self.assertEqual(
            len([v for v in by_id[s2["id"]]["versions"]]),
            2,
        )

        # Copying to ACT 0 creates a new archived shot without changing the
        # active timeline.
        copied = studio_db.place_shots(
            proj["id"], ep, [s1["id"]], "第零幕", "SCN 1", 1, mode="copy"
        )
        self.assertEqual(copied, 1)
        full = studio_db.get_project_full(proj["id"])
        archived = [s for s in full["shots"] if s["lifecycle"] == "archived"]
        self.assertEqual(len(archived), 2)
        self.assertTrue(any(s["id"] != s2["id"] and s["asset_id"] == "a1" for s in archived))

        # Moving out of the archive with ACT >= 1 restores an active shot at
        # the requested CLIP slot.
        studio_db.place_shots(
            proj["id"], ep, [s2["id"]], "第一幕", "SCN 1", 2, mode="move"
        )
        full = studio_db.get_project_full(proj["id"])
        active = sorted(
            [s for s in full["shots"] if s["lifecycle"] != "archived"],
            key=lambda s: s["timeline_order"],
        )
        self.assertEqual([s["id"] for s in active], [s1["id"], s2["id"], s3["id"]])
        self.assertEqual(active[1]["act"], "第一幕")

    def test_shot_feedback_and_finalize_batch(self) -> None:
        proj = studio_db.create_project({"title": "定稿反馈"})
        ep = proj["episodes"][0]["id"]
        s1 = studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "A", "asset_id": "a1",
             "feedback": "首帧红伞再远一点"},
        )
        s2 = studio_db.create_shot(
            proj["id"], ep,
            {"act": "第一幕", "scene": "SCN 1", "title": "B", "asset_id": "a2"},
        )

        studio_db.finalize_shots_batch(proj["id"], [s1["id"]], finalized=True)
        updated = studio_db.update_shot(
            proj["id"], s2["id"], {"feedback": "笛身朝向再转正", "finalized": True}
        )
        self.assertTrue(updated)

        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertEqual(by_id[s1["id"]]["feedback"], "首帧红伞再远一点")
        self.assertTrue(by_id[s1["id"]]["finalized"])
        self.assertEqual(by_id[s2["id"]]["feedback"], "笛身朝向再转正")
        self.assertTrue(by_id[s2["id"]]["finalized"])

        changed = studio_db.finalize_shots_batch(
            proj["id"], [s1["id"], s2["id"]], finalized=False
        )
        self.assertEqual(changed, 2)
        full = studio_db.get_project_full(proj["id"])
        by_id = {s["id"]: s for s in full["shots"]}
        self.assertFalse(by_id[s1["id"]]["finalized"])
        self.assertFalse(by_id[s2["id"]]["finalized"])

    def test_place_shots_across_episodes_and_projects(self) -> None:
        proj_a = studio_db.create_project({"title": "源项目", "first_episode_title": "序幕"})
        self.assertEqual(proj_a["episodes"][0]["title"], "序幕")
        ep_a1 = proj_a["episodes"][0]
        ep_a2 = studio_db.create_episode(proj_a["id"], {"title": "第二集"})
        proj_b = studio_db.create_project({"title": "目标项目"})
        ep_b1 = proj_b["episodes"][0]
        ep_b2 = studio_db.create_episode(proj_b["id"], {"title": "目标二集"})
        tb = studio_db.create_shot(
            proj_b["id"], ep_b1["id"],
            {"act": "第三幕", "scene": "SCN 3", "title": "目标镜头", "asset_id": "b1"},
        )

        s1 = studio_db.create_shot(proj_a["id"], ep_a1["id"], {"act": "第一幕", "scene": "SCN 1", "title": "镜头1", "asset_id": "a1"})
        s2 = studio_db.create_shot(proj_a["id"], ep_a1["id"], {"act": "第一幕", "scene": "SCN 1", "title": "镜头2", "asset_id": "a2"})
        s3 = studio_db.create_shot(proj_a["id"], ep_a1["id"], {"act": "第一幕", "scene": "SCN 1", "title": "镜头3", "asset_id": "a3"})
        studio_db.add_shot_version(s2["id"], "a2b", feedback="第二版")
        cue = studio_db.add_episode_audio_cue(
            proj_a["id"],
            ep_a1["id"],
            {
                "scope_type": "shot",
                "scope_key": s2["id"],
                "role": "dialogue",
                "asset_id": "dlg1",
                "title": "台词",
            },
        )

        # Move within the same project but to a different episode.
        moved = studio_db.place_shots(
            proj_a["id"],
            ep_a1["id"],
            [s2["id"]],
            "第二幕",
            "SCN 2",
            1,
            mode="move",
            target_project_id=proj_a["id"],
            target_episode_id=ep_a2["id"],
        )
        self.assertEqual(moved, 1)
        full_a = studio_db.get_project_full(proj_a["id"])
        moved_row = next(s for s in full_a["shots"] if s["id"] == s2["id"])
        self.assertEqual(moved_row["episode_id"], ep_a2["id"])
        self.assertEqual((moved_row["act"], moved_row["scene"]), ("第二幕", "SCN 2"))
        self.assertEqual(len(moved_row["versions"]), 2)
        source_left = sorted(
            [s for s in full_a["shots"] if s["episode_id"] == ep_a1["id"]],
            key=lambda row: row["timeline_order"],
        )
        self.assertEqual([s["id"] for s in source_left], [s1["id"], s3["id"]])
        self.assertEqual([s["timeline_order"] for s in source_left], [1, 2])
        cue_row = next(c for c in full_a["audio_cues"] if c["id"] == cue["id"])
        self.assertEqual(cue_row["episode_id"], ep_a2["id"])
        self.assertEqual(cue_row["scope_key"], s2["id"])

        # Invalid destinations are rejected.
        with self.assertRaises(KeyError) as ctx_proj:
            studio_db.place_shots(
                proj_a["id"], ep_a1["id"], [s1["id"]], "1", "1", 1,
                mode="move", target_project_id="proj_missing",
                target_episode_id=ep_b1["id"],
            )
        self.assertEqual(ctx_proj.exception.args[0], "target_project_not_found")
        with self.assertRaises(KeyError) as ctx_ep:
            studio_db.place_shots(
                proj_a["id"], ep_a1["id"], [s1["id"]], "1", "1", 1,
                mode="move", target_project_id=proj_b["id"],
                target_episode_id=ep_a1["id"],
            )
        self.assertEqual(ctx_ep.exception.args[0], "target_episode_not_found")

        # Copy to another project: versions and shot-scoped audio follow the copy.
        copied = studio_db.place_shots(
            proj_a["id"],
            ep_a2["id"],
            [s2["id"]],
            "1",
            "1",
            1,
            mode="copy",
            target_project_id=proj_b["id"],
            target_episode_id=ep_b2["id"],
        )
        self.assertEqual(copied, 1)
        full_b = studio_db.get_project_full(proj_b["id"])
        copied_row = next(s for s in full_b["shots"] if s["episode_id"] == ep_b2["id"])
        self.assertNotEqual(copied_row["id"], s2["id"])
        self.assertEqual(copied_row["title"], "镜头2")
        self.assertEqual(copied_row["asset_id"], "a2b")
        self.assertEqual(len(copied_row["versions"]), 2)
        active_copy = next(
            v for v in copied_row["versions"] if v["id"] == copied_row["active_version_id"]
        )
        self.assertEqual(active_copy["asset_id"], "a2b")
        copied_cue = next(
            c for c in full_b["audio_cues"]
            if c["scope_key"] == copied_row["id"] and c["episode_id"] == ep_b2["id"]
        )
        self.assertEqual(copied_cue["asset_id"], "dlg1")
        self.assertEqual(copied_cue["title"], "台词")
        # The source shot and its cue stay intact.
        full_a = studio_db.get_project_full(proj_a["id"])
        self.assertTrue(any(s["id"] == s2["id"] and s["episode_id"] == ep_a2["id"] for s in full_a["shots"]))
        self.assertTrue(any(c["id"] == cue["id"] and c["episode_id"] == ep_a2["id"] for c in full_a["audio_cues"]))

        # Move across projects: the same shot id changes project + episode.
        moved_cross = studio_db.place_shots(
            proj_a["id"],
            ep_a2["id"],
            [s2["id"]],
            "第三幕",
            "SCN 3",
            1,
            mode="move",
            target_project_id=proj_b["id"],
            target_episode_id=ep_b1["id"],
        )
        self.assertEqual(moved_cross, 1)
        full_a = studio_db.get_project_full(proj_a["id"])
        full_b = studio_db.get_project_full(proj_b["id"])
        self.assertFalse(any(s["id"] == s2["id"] for s in full_a["shots"]))
        cross_row = next(s for s in full_b["shots"] if s["id"] == s2["id"])
        self.assertEqual(cross_row["episode_id"], ep_b1["id"])
        self.assertEqual((cross_row["act"], cross_row["scene"]), ("第三幕", "SCN 3"))
        self.assertEqual(len(cross_row["versions"]), 2)
        ep_b1_rows = sorted(
            [s for s in full_b["shots"] if s["episode_id"] == ep_b1["id"]],
            key=lambda row: row["timeline_order"],
        )
        self.assertEqual([s["id"] for s in ep_b1_rows], [s2["id"], tb["id"]])
        self.assertEqual([s["timeline_order"] for s in ep_b1_rows], [1, 2])
        moved_cue = next(c for c in full_b["audio_cues"] if c["id"] == cue["id"])
        self.assertEqual(moved_cue["episode_id"], ep_b1["id"])
        self.assertEqual(moved_cue["scope_key"], s2["id"])
        self.assertEqual([c["id"] for c in full_a["audio_cues"] if c["id"] == cue["id"]], [])

        self.assertEqual(
            [item["title"] for item in studio_db.list_episode_options(proj_b["id"])],
            ["第一集", "目标二集"],
        )

    def test_copy_shots_refs_same_project_kept_cross_project_omitted(self) -> None:
        proj = studio_db.create_project({"title": "引用携带测试"})
        ep1 = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "第一集"})
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})
        other = studio_db.create_project({"title": "目标项目"})
        ep_other = other["episodes"][0]
        sa = studio_db.create_studio_asset(
            proj["id"], {"type": "character", "name": "角色甲", "active_asset_id": "sa_ref"}
        )
        shot = studio_db.create_shot(proj["id"], ep1["id"], {"title": "带引用分镜"})
        studio_db.update_shot(proj["id"], shot["id"], {"asset_refs": [sa["id"]]})

        # Same-project copy keeps the project-scoped studio asset ref.
        studio_db.place_shots(
            proj["id"], ep1["id"], [shot["id"]], "第一幕", "SCN 1", 1,
            mode="copy", target_project_id=proj["id"], target_episode_id=ep2["id"],
        )
        full = studio_db.get_project_full(proj["id"])
        same_copy = next(
            s for s in full["shots"] if s["episode_id"] == ep2["id"] and s["id"] != shot["id"]
        )
        self.assertEqual(same_copy["asset_refs"], [sa["id"]])

        # Cross-project copy omits project-scoped studio asset refs.
        studio_db.place_shots(
            proj["id"], ep1["id"], [shot["id"]], "第一幕", "SCN 1", 1,
            mode="copy", target_project_id=other["id"], target_episode_id=ep_other["id"],
        )
        full_other = studio_db.get_project_full(other["id"])
        cross_copy = next(s for s in full_other["shots"] if s["id"] != shot["id"])
        self.assertEqual(cross_copy["asset_refs"], [])

    def test_asset_collections_and_episode_publish_home(self) -> None:
        proj = studio_db.create_project({"title": "Collection & EpHome"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})

        parent = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "战士", "active_asset_id": "a_w"})
        child = studio_db.create_studio_asset(proj["id"], {"type": "prop", "name": "长剑", "active_asset_id": "a_sw"})
        grp = studio_db.group_studio_assets(proj["id"], [parent["id"], child["id"]])
        self.assertEqual(grp["parent_id"], parent["id"])
        self.assertEqual(grp["updated"], 1)

        # Update episode publish info + multi-aspect covers + publications
        self.assertTrue(
            studio_db.update_episode_publish(
                proj["id"],
                ep["id"],
                {
                    "publish_title": "雪满空山 EP01",
                    "publish_desc": "AI 动画短片第一集",
                    "publish_tags": "国风, AI动画",
                    "covers": {"3:4": {"asset_id": "a_cov34"}, "16:9": {"asset_id": "a_cov169"}},
                },
            )
        )
        pub = studio_db.save_episode_publication(
            proj["id"],
            ep["id"],
            {"platform": "B站", "url": "https://bilibili.com/video/BV1xx", "views": 1200, "likes": 85, "favorites": 40, "comments": 12},
        )
        self.assertTrue(pub["id"].startswith("pub_"))

        full = studio_db.get_project_full(proj["id"])
        child_row = next(a for a in full["assets"] if a["id"] == child["id"])
        self.assertEqual(child_row["parent_id"], parent["id"])

        ep_row = next(e for e in full["episodes"] if e["id"] == ep["id"])
        self.assertEqual(ep_row["publish_title"], "雪满空山 EP01")
        self.assertIn("3:4", ep_row["covers"])
        self.assertIn("16:9", ep_row["covers"])
        self.assertEqual(len(ep_row["publications"]), 1)
        self.assertEqual(ep_row["publications"][0]["views"], 1200)

        self.assertTrue(studio_db.delete_episode_publication(proj["id"], ep["id"], pub["id"]))
        self.assertTrue(studio_db.delete_studio_asset(proj["id"], parent["id"]))
        full2 = studio_db.get_project_full(proj["id"])
        child_after = next(a for a in full2["assets"] if a["id"] == child["id"])
        self.assertEqual(child_after["parent_id"], "")

    def test_audio_cues_crud_and_nle_export(self) -> None:
        import json
        import tempfile
        import xml.etree.ElementTree as ET
        from unittest import mock

        proj = studio_db.create_project({"title": "Audio Cue Suite"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "Sound Ep"})
        sa_bgm = studio_db.create_studio_asset(proj["id"], {"type": "bgm", "name": "古筝主题", "active_asset_id": "aid_bgm1"})
        sa_char = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "林晚", "active_asset_id": "aid_char1"})

        # list_studio_audio_choices only returns audio types
        audio_choices = studio_db.list_studio_audio_choices(f"[{proj['id']}]")
        self.assertTrue(any(sa_bgm["id"] in c for c in audio_choices))
        self.assertFalse(any(sa_char["id"] in c for c in audio_choices))

        # WaxaLoadProjectAudio prompt ref extraction
        refs = studio_db.extract_project_asset_refs_from_prompt(
            {"1": {"class_type": "WaxaLoadProjectAudio", "inputs": {"asset": f"BGM · 古筝主题 [{sa_bgm['id']}]"}}},
            proj["id"],
        )
        self.assertEqual(refs, [sa_bgm["id"]])

        s1 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "开场", "seconds": 4.0, "asset_id": "aid_v1"})
        s2 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 2", "title": "对白", "seconds": 6.0, "asset_id": "aid_v2"})

        c_ep = studio_db.add_episode_audio_cue(
            proj["id"], ep["id"], {"scope_type": "episode", "role": "bgm", "studio_asset_id": sa_bgm["id"]}
        )
        c_shot = studio_db.add_episode_audio_cue(
            proj["id"], ep["id"], {"scope_type": "shot", "scope_key": s2["id"], "role": "dialogue", "asset_id": "aid_dlg1", "title": "林晚台词"}
        )

        full = studio_db.get_project_full(proj["id"])
        self.assertEqual(len(full["audio_cues"]), 2)
        self.assertEqual(full["audio_cues"][0]["asset_id"], "aid_bgm1")

        with tempfile.TemporaryDirectory() as tmp:
            v1 = os.path.join(tmp, "v1.mp4")
            v2 = os.path.join(tmp, "v2.mp4")
            bgm_f = os.path.join(tmp, "bgm.mp3")
            dlg_f = os.path.join(tmp, "dlg.wav")
            for f in (v1, v2, bgm_f, dlg_f):
                with open(f, "wb") as fp:
                    fp.write(b"0")

            media_map = {
                "aid_v1": {"id": "aid_v1", "path": v1, "kind": "video"},
                "aid_v2": {"id": "aid_v2", "path": v2, "kind": "video"},
                "aid_bgm1": {"id": "aid_bgm1", "path": bgm_f, "kind": "audio"},
                "aid_dlg1": {"id": "aid_dlg1", "path": dlg_f, "kind": "audio"},
            }
            def _has_audio(path: str) -> bool:
                return os.path.splitext(path)[1].lower() in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")

            with mock.patch.object(studio_db, "resolve_media_map", side_effect=lambda ids: {i: media_map[i] for i in ids if i in media_map}), \
                 mock.patch.object(studio_nle, "_probe_has_audio", side_effect=_has_audio), \
                 mock.patch.object(studio_nle._common(), "output_dir", return_value=tmp), \
                 mock.patch.dict(os.environ, {"LOCALAPPDATA": ""}):
                xml_res = studio_nle.export_fcp7_xmeml(proj["id"], ep["id"], fps=24)
                self.assertTrue(xml_res["ok"])
                with open(xml_res["abs_path"], "rb") as xfp:
                    xml_raw = xfp.read()
                root = ET.fromstring(xml_raw.split(b"<!DOCTYPE xmeml>\n", 1)[1])
                audio_tracks = root.findall(".//media/audio/track")
                # 1 embedded-audio track + 2 role cue tracks (bgm, dialogue)
                self.assertEqual(len(audio_tracks), 3)
                audio_clips = root.findall(".//media/audio/track/clipitem")
                self.assertEqual(len(audio_clips), 4)
                # Embedded audio clipitems reference the video file and carry sourcetrack.
                embedded = [c for c in audio_clips if (c.find("file").get("id") or "").startswith("file_")]
                self.assertEqual(len(embedded), 2)
                for clip in embedded:
                    self.assertEqual(clip.find("sourcetrack/mediatype").text, "audio")
                    self.assertEqual(clip.find("sourcetrack/trackindex").text, "1")

                jy_res = studio_nle.export_jianying_draft(proj["id"], ep["id"])
                self.assertTrue(jy_res["ok"])
                with open(os.path.join(jy_res["draft_dir"], "draft_content.json"), encoding="utf-8") as jfp:
                    draft = json.loads(jfp.read())
                self.assertEqual(len(draft["materials"]["audios"]), 2)
                audio_track_list = [t for t in draft["tracks"] if t["type"] == "audio"]
                self.assertEqual(len(audio_track_list), 2)

        self.assertTrue(studio_db.delete_episode_audio_cue(proj["id"], c_ep["id"]))
        self.assertTrue(studio_db.delete_episode_audio_cue(proj["id"], c_shot["id"]))
        self.assertEqual(len(studio_db.get_project_full(proj["id"])["audio_cues"]), 0)

    def test_import_storyboard_script_and_production_plan(self) -> None:
        proj = studio_db.create_project({"title": "Script Import"})
        ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "Pilot"})
        sa_hero = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "林晚", "active_asset_id": "aid_h"})
        sa_house = studio_db.create_studio_asset(proj["id"], {"type": "scene", "name": "古宅", "active_asset_id": "aid_s"})

        md_script = (
            "# 第一幕\n"
            "## SCN 1\n"
            "- [全景][4s] 雨夜古宅外景 | prompt: rainy mansion | dialogue: 旁白开始 | refs: 古宅\n"
            "- [近景][3.5s] 林晚推门 | prompt: pushing wooden door | refs: 林晚, 古宅\n"
        )
        res_md = studio_db.import_storyboard_script(proj["id"], ep["id"], md_script)
        self.assertTrue(res_md["ok"])
        self.assertEqual(res_md["format"], "markdown")
        self.assertEqual(res_md["created_count"], 2)
        self.assertEqual(res_md["shots"][0]["asset_refs"], [sa_house["id"]])
        self.assertEqual(res_md["shots"][1]["asset_refs"], [sa_hero["id"], sa_house["id"]])

        csv_script = "act,scene,title,shot_size,seconds,prompt,refs\n2,1,大厅重逢,中景,5,reunion in hall,林晚\n"
        res_csv = studio_db.import_storyboard_script(proj["id"], ep["id"], csv_script)
        self.assertTrue(res_csv["ok"])
        self.assertEqual(res_csv["format"], "csv")
        self.assertEqual(res_csv["created_count"], 1)

        json_script = '[{"act": "第二幕", "scene": "SCN 2", "title": "尾声", "seconds": 6, "prompt": "ending"}]'
        res_json = studio_db.import_storyboard_script(proj["id"], ep["id"], json_script)
        self.assertTrue(res_json["ok"])
        self.assertEqual(res_json["format"], "json")
        self.assertEqual(res_json["created_count"], 1)

        # Production plan returns all 4 empty shots with coordinates and ref assets
        plan = studio_db.get_episode_production_plan(proj["id"], ep["id"])
        self.assertIsNotNone(plan)
        self.assertEqual(plan["summary"]["total_shots"], 4)
        self.assertEqual(plan["summary"]["missing_shots"], 4)
        self.assertEqual(plan["missing_shots"][0]["act_num"], 1)
        self.assertEqual(plan["missing_shots"][0]["scene_num"], 1)
        self.assertEqual(plan["missing_shots"][0]["clip_num"], 1)
        self.assertEqual(len(plan["missing_shots"][1]["ref_assets"]), 2)
        self.assertEqual(plan["missing_shots"][2]["act_num"], 2)

    def test_unified_asset_and_shot_metadata_sync(self) -> None:
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            adb = os.path.join(tmp, "comfyui.db")
            con = sqlite3.connect(adb)
            con.executescript(
                """
                CREATE TABLE asset_contents (id TEXT PRIMARY KEY, path TEXT, size_bytes INTEGER, mtime_ns INTEGER, is_missing INTEGER DEFAULT 0);
                CREATE TABLE assets (id TEXT PRIMARY KEY, name TEXT, mime_type TEXT, content_id TEXT, user_metadata TEXT, system_metadata TEXT, job_id TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE asset_tags (asset_id TEXT, tag_name TEXT, origin TEXT, added_at TEXT, PRIMARY KEY (asset_id, tag_name));
                """
            )
            p = r"D:\AI\Output\Projects\Test\EP01\Act01_Scn02_Clip002_待雪邀饮_v1.png"
            con.execute("INSERT INTO asset_contents VALUES ('c1', ?, 100, 1, 1)", (p,))
            con.execute("INSERT INTO asset_contents VALUES ('c2', ?, 100, 2, 0)", (p,))
            con.execute(
                "INSERT INTO assets (id, name, mime_type, content_id, user_metadata) VALUES ('old_id', 'x.png', 'image/png', 'c1', ?)",
                (json.dumps({"waxa_title": "待雪邀饮", "waxa_description": "炉边邀饮"}, ensure_ascii=False),),
            )
            con.execute("INSERT INTO assets (id, name, mime_type, content_id, user_metadata) VALUES ('new_id', 'x.png', 'image/png', 'c2', NULL)")
            for t in ("output", "missing", "EP09", "小吴"):
                con.execute("INSERT INTO asset_tags VALUES ('old_id', ?, 'manual', 'now')", (t,))
            con.execute("INSERT INTO asset_tags VALUES ('new_id', 'output', 'system', 'now')")
            con.commit()
            con.close()

            prev_env = os.environ.get("WAXA_ASSETS_DB")
            os.environ["WAXA_ASSETS_DB"] = adb
            try:
                attrs = studio_db.get_asset_attrs_map(["new_id"])
                self.assertEqual(attrs["new_id"]["title"], "待雪邀饮")
                self.assertEqual(attrs["new_id"]["description"], "炉边邀饮")
                self.assertIn("EP09", attrs["new_id"]["tags"])
                self.assertIn("小吴", attrs["new_id"]["tags"])
                self.assertNotIn("missing", attrs["new_id"]["tags"])

                proj = studio_db.create_project({"title": "Meta Sync"})
                ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "First"})
                shot = studio_db.create_shot(proj["id"], ep["id"], {"title": "Clip 1", "asset_id": "old_id"})

                detail = studio_db.get_project_full(proj["id"])
                srow = next(s for s in detail["shots"] if s["id"] == shot["id"])
                self.assertEqual(srow["title"], "待雪邀饮")
                self.assertEqual(srow["description"], "炉边邀饮")
                self.assertIn("小吴", srow["tags"])

                studio_db.update_shot(proj["id"], shot["id"], {
                    "title": "新标题",
                    "prompt": "新描述内容",
                    "tags": ["output", "夜雪", "特写"],
                })
                attrs2 = studio_db.get_asset_attrs_map(["new_id"])
                self.assertEqual(attrs2["new_id"]["title"], "新标题")
                self.assertEqual(attrs2["new_id"]["description"], "新描述内容")
                self.assertEqual(set(attrs2["new_id"]["tags"]), {"output", "夜雪", "特写"})

                studio_db.sync_shot_attrs_from_asset("new_id", title="资产改标题", description="资产改描述")
                detail2 = studio_db.get_project_full(proj["id"])
                srow2 = next(s for s in detail2["shots"] if s["id"] == shot["id"])
                self.assertEqual(srow2["title"], "资产改标题")
                self.assertEqual(srow2["prompt"], "资产改描述")

                # Adding a second version to the shot groups both assets in assets.db
                con = sqlite3.connect(adb)
                con.execute("INSERT INTO asset_contents VALUES ('c3', ?, 120, 3, 0)", (p + "_v2.png",))
                con.execute("INSERT INTO assets (id, name, mime_type, content_id, created_at) VALUES ('v2_id', 'v2.png', 'image/png', 'c3', '2026-12-15T17:00:00')")
                con.commit()
                con.close()

                v2_res = studio_db.add_shot_version(shot["id"], "v2_id")
                self.assertEqual(v2_res["version"], "v2")

                con = sqlite3.connect(adb)
                m_old = json.loads(con.execute("SELECT user_metadata FROM assets WHERE id = 'old_id'").fetchone()[0])
                m_new = json.loads(con.execute("SELECT user_metadata FROM assets WHERE id = 'new_id'").fetchone()[0])
                m_v2 = json.loads(con.execute("SELECT user_metadata FROM assets WHERE id = 'v2_id'").fetchone()[0])
                con.close()
                self.assertEqual(m_old["waxa_version"]["set"], m_v2["waxa_version"]["set"])
                self.assertEqual(m_new["waxa_version"], m_old["waxa_version"])
                self.assertFalse(m_old["waxa_version"]["main"])
                self.assertTrue(m_v2["waxa_version"]["main"])
            finally:
                if prev_env is None:
                    os.environ.pop("WAXA_ASSETS_DB", None)
                else:
                    os.environ["WAXA_ASSETS_DB"] = prev_env

    def test_normalize_episode_filenames_swap_and_archived(self) -> None:
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            out_root = os.path.join(tmp, "output")
            ep_dir = os.path.join(out_root, "Projects", "NormProj", "EP01_Pilot")
            os.makedirs(ep_dir, exist_ok=True)
            f1 = os.path.join(ep_dir, "Act01_Scn01_Clip001_Alpha_v1.png")
            f2 = os.path.join(ep_dir, "Act01_Scn01_Clip002_Beta_v1.png")
            f3 = os.path.join(ep_dir, "Act01_Scn01_Clip003_Old_v1.png")
            for p in (f1, f2, f3):
                with open(p, "wb") as fp:
                    fp.write(b"png")

            adb = os.path.join(tmp, "comfyui.db")
            con = sqlite3.connect(adb)
            con.executescript(
                """
                CREATE TABLE asset_contents (id TEXT PRIMARY KEY, path TEXT, size_bytes INTEGER, mtime_ns INTEGER, is_missing INTEGER DEFAULT 0);
                CREATE TABLE assets (id TEXT PRIMARY KEY, name TEXT, mime_type TEXT, content_id TEXT, user_metadata TEXT, system_metadata TEXT, job_id TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE asset_tags (asset_id TEXT, tag_name TEXT, origin TEXT, added_at TEXT, PRIMARY KEY (asset_id, tag_name));
                """
            )
            for idx, (aid, cid, fp) in enumerate([("a1", "c1", f1), ("a2", "c2", f2), ("a3", "c3", f3)], start=1):
                con.execute("INSERT INTO asset_contents VALUES (?, ?, 3, ?, 0)", (cid, fp, idx))
                con.execute("INSERT INTO assets (id, name, mime_type, content_id) VALUES (?, ?, 'image/png', ?)", (aid, os.path.basename(fp), cid))
            con.commit()
            con.close()

            prev_env = os.environ.get("WAXA_ASSETS_DB")
            os.environ["WAXA_ASSETS_DB"] = adb
            try:
                proj = studio_db.create_project({"title": "NormProj"})
                ep = studio_db.create_episode(proj["id"], {"code": "EP01", "title": "Pilot"})
                s1 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "Alpha", "asset_id": "a1"})
                s2 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "Beta", "asset_id": "a2"})
                s3 = studio_db.create_shot(proj["id"], ep["id"], {"act": "第一幕", "scene": "SCN 1", "title": "Old", "asset_id": "a3"})

                # Swap s2 before s1 and archive s3
                studio_db.reorder_shots(proj["id"], ep["id"], [s2["id"], s1["id"], s3["id"]])
                studio_db.archive_shots_batch(proj["id"], [s3["id"]], archived=True)

                preview = studio_db.normalize_episode_filenames(proj["id"], ep["id"], dry_run=True, output_root=out_root)
                self.assertEqual(preview["summary"]["rename_count"], 2)
                self.assertEqual(preview["summary"]["archive_rename_count"], 1)

                executed = studio_db.normalize_episode_filenames(proj["id"], ep["id"], dry_run=False, output_root=out_root)
                self.assertEqual(executed["executed"]["renamed"], 2)
                self.assertEqual(executed["executed"]["archived_renamed"], 1)
                self.assertEqual(executed["executed"]["errors"], [])

                exp_b = os.path.join(ep_dir, "Act01_Scn01_Clip001_Beta_v1.png")
                exp_a = os.path.join(ep_dir, "Act01_Scn01_Clip002_Alpha_v1.png")
                exp_arch = os.path.join(ep_dir, "archived_Act01_Scn01_Clip003_Old_v1.png")
                self.assertTrue(os.path.isfile(exp_b))
                self.assertTrue(os.path.isfile(exp_a))
                self.assertTrue(os.path.isfile(exp_arch))

                con = sqlite3.connect(adb)
                p_a2 = con.execute("SELECT ac.path, a.name FROM assets a JOIN asset_contents ac ON ac.id = a.content_id WHERE a.id = 'a2'").fetchone()
                con.close()
                self.assertEqual(os.path.abspath(p_a2[0]), os.path.abspath(exp_b))
                self.assertEqual(p_a2[1], "Act01_Scn01_Clip001_Beta_v1.png")
            finally:
                if prev_env is None:
                    os.environ.pop("WAXA_ASSETS_DB", None)
                else:
                    os.environ["WAXA_ASSETS_DB"] = prev_env

    def test_load_project_asset_structured_and_ref_extraction(self) -> None:
        proj = studio_db.create_project({"title": "Ref Node Test"})
        ep1 = proj["episodes"][0]["id"]
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})["id"]
        sa_c = studio_db.create_studio_asset(proj["id"], {"type": "character", "name": "主角"})
        sa_b = studio_db.create_studio_asset(proj["id"], {"type": "bgm", "name": "古风BGM"})
        sa_ep1 = studio_db.create_studio_asset(
            proj["id"], {"type": "character", "name": "EP1限定角色", "episode_id": ep1}
        )
        sa_ep2 = studio_db.create_studio_asset(
            proj["id"], {"type": "character", "name": "EP2限定角色", "episode_id": ep2}
        )
        sa_ep1_bgm = studio_db.create_studio_asset(
            proj["id"], {"type": "bgm", "name": "EP1限定BGM", "episode_id": ep1}
        )

        img_items = studio_db.list_studio_assets_structured(proj["id"], media_kind="image")
        aud_items = studio_db.list_studio_assets_structured(proj["id"], media_kind="audio")
        self.assertEqual([x["id"] for x in img_items], [sa_c["id"]])
        self.assertEqual([x["id"] for x in aud_items], [sa_b["id"]])

        ep1_img_items = studio_db.list_studio_assets_structured(
            proj["id"], media_kind="image", episode_id=ep1
        )
        ep1_img_ids = [x["id"] for x in ep1_img_items]
        self.assertIn(sa_c["id"], ep1_img_ids)
        self.assertIn(sa_ep1["id"], ep1_img_ids)
        self.assertNotIn(sa_ep2["id"], ep1_img_ids)
        ep1_character = next(x for x in ep1_img_items if x["id"] == sa_ep1["id"])
        self.assertEqual(ep1_character["episode_id"], ep1)

        ep1_audio_ids = [
            x["id"]
            for x in studio_db.list_studio_assets_structured(
                proj["id"], media_kind="audio", episode_id=ep1
            )
        ]
        self.assertEqual(ep1_audio_ids, [sa_b["id"], sa_ep1_bgm["id"]])

        ep1_choices = studio_db.list_studio_asset_choices(
            f"[{proj['id']}]", episode_id=ep1
        )
        ep1_choice_text = "\n".join(ep1_choices)
        self.assertIn(sa_c["id"], ep1_choice_text)
        self.assertIn(sa_ep1["id"], ep1_choice_text)
        self.assertNotIn(sa_ep2["id"], ep1_choice_text)

        import asyncio

        asset_routes = _load("studio_asset_routes", "studio_asset_routes.py")

        class EpisodeAssetRequest:
            query = {
                "project": f"[{proj['id']}]",
                "episode_id": ep1,
                "structured": "1",
                "media_kind": "image",
            }

        response = asyncio.run(asset_routes.studio_asset_choices(EpisodeAssetRequest()))
        route_payload = json.loads(response.body.decode("utf-8"))
        self.assertEqual(
            [x["id"] for x in route_payload["items"]],
            [sa_c["id"], sa_ep1["id"]],
        )

        refs = studio_db.extract_project_asset_refs_from_prompt(
            {
                "1": {
                    "class_type": "WaxaLoadProjectAsset",
                    "inputs": {
                        "selection_json": json.dumps({"selected": [{"id": sa_c["id"], "type": "character"}]}),
                    },
                },
                "2": {
                    "class_type": "WaxaLoadProjectAudio",
                    "inputs": {
                        "selection_json": json.dumps({"selected": [{"id": sa_b["id"], "type": "bgm"}]}),
                    },
                },
            },
            proj["id"],
        )
        self.assertEqual(refs, [sa_c["id"], sa_b["id"]])

    def test_asset_ids_in_other_projects_covers_every_reference_kind(self) -> None:
        # No studio DB yet: the picker filter must stay usable and return empty.
        self.assertEqual(studio_db.asset_ids_in_other_projects("any"), [])

        current = studio_db.create_project({"title": "当前项目"})
        other = studio_db.create_project({"title": "其他项目"})
        archived = studio_db.create_project({"title": "已归档项目"})
        cur_ep = current["episodes"][0]["id"]
        other_ep = other["episodes"][0]["id"]
        arch_ep = archived["episodes"][0]["id"]

        # References owned by the project being edited must never be excluded.
        studio_db.create_shot(current["id"], cur_ep, {"title": "自用分镜", "asset_id": "own-shot"})
        studio_db.create_studio_asset(
            current["id"],
            {"type": "character", "name": "自用设定", "active_asset_id": "own-sa"},
        )
        studio_db.record_cut(current["id"], cur_ep, "自用成片", "own-cut", 3.0)
        studio_db.update_project(current["id"], {"cover_asset_id": "own-cover"})

        # Active other project: shot, shot version, studio asset (active +
        # version), cut and cover are all references to exclude.
        studio_db.create_shot(other["id"], other_ep, {"title": "分镜", "asset_id": "other-shot"})
        versioned_shot = studio_db.create_shot(
            other["id"], other_ep, {"title": "带版本分镜", "asset_id": "other-shot-base"}
        )
        studio_db.add_shot_version(versioned_shot["id"], "other-shot-version")
        other_sa = studio_db.create_studio_asset(
            other["id"],
            {"type": "prop", "name": "道具", "active_asset_id": "other-sa"},
        )
        studio_db.add_studio_asset_version(other_sa["id"], "other-sa-version")
        studio_db.record_cut(other["id"], other_ep, "成片", "other-cut", 2.0)
        studio_db.update_project(other["id"], {"cover_asset_id": "other-cover"})

        # Archiving keeps references inside the project, so archived projects
        # and archived shots still count as "already used".
        studio_db.create_shot(archived["id"], arch_ep, {"title": "归档分镜", "asset_id": "archived-shot"})
        studio_db.create_studio_asset(
            archived["id"],
            {"type": "prop", "name": "归档设定", "active_asset_id": "archived-sa"},
        )
        studio_db.record_cut(archived["id"], arch_ep, "归档成片", "archived-cut", 1.0)
        studio_db.update_project(archived["id"], {"cover_asset_id": "archived-cover"})
        removed_shot = studio_db.create_shot(
            other["id"], other_ep, {"title": "已删分镜", "asset_id": "removed-shot"}
        )
        with studio_db.connect() as conn:
            conn.execute(
                "UPDATE projects SET lifecycle = 'archived' WHERE id = ?", (archived["id"],)
            )
            conn.execute(
                "UPDATE shots SET lifecycle = 'archived' WHERE id = ?", (removed_shot["id"],)
            )

        excluded = set(studio_db.asset_ids_in_other_projects(current["id"]))
        self.assertEqual(
            excluded,
            {
                "other-shot",
                "other-shot-base",
                "other-shot-version",
                "other-sa",
                "other-sa-version",
                "other-cut",
                "other-cover",
                "archived-shot",
                "archived-sa",
                "archived-cut",
                "archived-cover",
                "removed-shot",
            },
        )
        for own in ("own-shot", "own-sa", "own-cut", "own-cover"):
            self.assertNotIn(own, excluded)

        # With no excluded project, the current project's own references are
        # part of the returned set as well.
        everything = set(studio_db.asset_ids_in_other_projects(""))
        self.assertTrue(excluded.issubset(everything))
        self.assertTrue({"own-shot", "own-sa", "own-cut", "own-cover"}.issubset(everything))

    def test_asset_ids_in_other_episodes_only_covers_other_episode_refs(self) -> None:
        self.assertEqual(studio_db.asset_ids_in_other_episodes("", "ep"), [])
        proj = studio_db.create_project({"title": "当前项目"})
        ep1 = proj["episodes"][0]["id"]
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})["id"]
        ep3 = studio_db.create_episode(proj["id"], {"code": "EP03", "title": "归档集"})["id"]

        # Current episode and other projects are never part of this filter.
        studio_db.create_shot(proj["id"], ep1, {"title": "当前集", "asset_id": "own-ep"})
        other_proj = studio_db.create_project({"title": "其他项目"})
        studio_db.create_shot(
            other_proj["id"], other_proj["episodes"][0]["id"],
            {"title": "其他项目分镜", "asset_id": "other-project"},
        )

        studio_db.create_shot(proj["id"], ep2, {"title": "第二集", "asset_id": "ep2-shot"})
        versioned = studio_db.create_shot(
            proj["id"], ep2, {"title": "第二集版本", "asset_id": "ep2-base"}
        )
        studio_db.add_shot_version(versioned["id"], "ep2-version")
        studio_db.record_cut(proj["id"], ep2, "第二集成片", "ep2-cut", 2.0)

        # Archived shots and archived episodes remain part of the project and
        # still count as selected.
        archived_shot = studio_db.create_shot(
            proj["id"], ep2, {"title": "归档镜头", "asset_id": "ep2-archived"}
        )
        studio_db.archive_shots_batch(proj["id"], [archived_shot["id"]], archived=True)
        studio_db.create_shot(proj["id"], ep3, {"title": "归档集镜头", "asset_id": "ep3-shot"})
        with studio_db.connect() as conn:
            conn.execute(
                "UPDATE episodes SET lifecycle = 'archived' WHERE id = ?", (ep3,)
            )

        excluded = set(studio_db.asset_ids_in_other_episodes(proj["id"], ep1))
        self.assertEqual(
            excluded,
            {"ep2-shot", "ep2-base", "ep2-version", "ep2-cut",
             "ep2-archived", "ep3-shot"},
        )
        for aid in ("own-ep", "other-project"):
            self.assertNotIn(aid, excluded)

        # The current episode changes the scope.
        self.assertEqual(
            set(studio_db.asset_ids_in_other_episodes(proj["id"], ep2)),
            {"own-ep", "ep3-shot"},
        )

    def test_asset_ids_in_episode_includes_archived_and_versions(self) -> None:
        proj = studio_db.create_project({"title": "当前项目"})
        ep1 = proj["episodes"][0]["id"]
        ep2 = studio_db.create_episode(proj["id"], {"code": "EP02", "title": "第二集"})["id"]

        studio_db.create_shot(proj["id"], ep1, {"title": "当前集", "asset_id": "ep-self"})
        versioned = studio_db.create_shot(
            proj["id"], ep1, {"title": "带版本", "asset_id": "ep-base"}
        )
        studio_db.add_shot_version(versioned["id"], "ep-version")
        archived = studio_db.create_shot(
            proj["id"], ep1, {"title": "已归档", "asset_id": "ep-archived"}
        )
        studio_db.archive_shots_batch(proj["id"], [archived["id"]], archived=True)
        studio_db.record_cut(proj["id"], ep1, "本集成片", "ep-cut", 2.0)
        # Another episode must not leak into this episode's exclusion set.
        studio_db.create_shot(proj["id"], ep2, {"title": "其他集", "asset_id": "ep-other"})

        self.assertEqual(
            set(studio_db.asset_ids_in_episode(proj["id"], ep1)),
            {"ep-self", "ep-base", "ep-version", "ep-archived", "ep-cut"},
        )

    def test_project_lifecycle_archive_roundtrip_and_include_archived(self) -> None:
        proj = studio_db.create_project({"title": "待归档项目"})
        pid = proj["id"]
        self.assertIn(pid, {p["id"] for p in studio_db.list_projects()})

        studio_db.update_project(pid, {"lifecycle": "archived"})
        self.assertNotIn(pid, {p["id"] for p in studio_db.list_projects()})
        archived = studio_db.list_projects(include_archived=True)
        match = [p for p in archived if p["id"] == pid]
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["lifecycle"], "archived")

        studio_db.update_project(pid, {"lifecycle": "active"})
        self.assertIn(pid, {p["id"] for p in studio_db.list_projects()})

    def test_studio_asset_archive_is_filtered_unless_requested(self) -> None:
        proj = studio_db.create_project({"title": "资产归档项目"})
        asset = studio_db.create_studio_asset(
            proj["id"], {"type": "prop", "name": "归档道具"}
        )
        studio_db.update_studio_asset(
            proj["id"], asset["id"], {"lifecycle": "archived"}
        )
        active = studio_db.get_project_full(proj["id"])
        self.assertNotIn(asset["id"], {a["id"] for a in active["assets"]})
        with_archived = studio_db.get_project_full(proj["id"], include_archived=True)
        found = [a for a in with_archived["assets"] if a["id"] == asset["id"]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["lifecycle"], "archived")

    def test_studio_collection_default_child_lifecycle_cleanup(self) -> None:
        proj = studio_db.create_project({"title": "集合默认资产"})
        pid = proj["id"]
        parent = studio_db.create_studio_asset(
            pid, {"type": "character", "name": "小吴", "active_asset_id": "aid-wu"}
        )
        green = studio_db.create_studio_asset(
            pid,
            {
                "type": "costume",
                "name": "绿色套装",
                "active_asset_id": "aid-green",
                "parent_id": parent["id"],
            },
        )
        other = studio_db.create_studio_asset(
            pid, {"type": "costume", "name": "其他", "active_asset_id": "aid-other"}
        )
        # Only direct children can become the default asset.
        self.assertFalse(
            studio_db.set_studio_asset_default_child(pid, parent["id"], other["id"])
        )
        self.assertTrue(
            studio_db.set_studio_asset_default_child(pid, parent["id"], green["id"])
        )
        full = studio_db.get_project_full(pid)
        parent_row = next(a for a in full["assets"] if a["id"] == parent["id"])
        self.assertEqual(parent_row["default_child_id"], green["id"])

        # Archiving the default child clears the pointer so the cover falls back.
        studio_db.update_studio_asset(pid, green["id"], {"lifecycle": "archived"})
        full = studio_db.get_project_full(pid)
        parent_row = next(a for a in full["assets"] if a["id"] == parent["id"])
        self.assertEqual(parent_row["default_child_id"], "")
        studio_db.update_studio_asset(pid, green["id"], {"lifecycle": "active"})

        # Moving a child out of the collection also clears its default status.
        studio_db.set_studio_asset_default_child(pid, parent["id"], green["id"])
        studio_db.update_studio_asset(pid, green["id"], {"parent_id": ""})
        full = studio_db.get_project_full(pid)
        parent_row = next(a for a in full["assets"] if a["id"] == parent["id"])
        self.assertEqual(parent_row["default_child_id"], "")

    def test_references_outside_studio_asset_guard_disk_delete(self) -> None:
        proj = studio_db.create_project({"title": "删除保护"})
        pid = proj["id"]
        parent = studio_db.create_studio_asset(
            pid, {"type": "character", "name": "集合", "active_asset_id": "aid-parent"}
        )
        child = studio_db.create_studio_asset(
            pid,
            {
                "type": "costume",
                "name": "子资产",
                "active_asset_id": "aid-child",
                "parent_id": parent["id"],
            },
        )
        studio_db.add_studio_asset_version(child["id"], "aid-child-v2")
        self.assertEqual(
            set(studio_db.studio_asset_media_ids(pid, child["id"])),
            {"aid-child", "aid-child-v2"},
        )
        blocked = set(
            studio_db.asset_ids_referenced_outside_studio_asset(pid, child["id"])
        )
        # The parent collection keeps its own media, but the child's media is
        # not referenced anywhere else yet.
        self.assertNotIn("aid-child", blocked)
        self.assertNotIn("aid-child-v2", blocked)
        # A shot using one of the child's files must block disk deletion.
        studio_db.create_shot(
            pid,
            proj["episodes"][0]["id"],
            {"title": "引用子资产", "asset_id": "aid-child-v2"},
        )
        blocked = studio_db.asset_ids_referenced_outside_studio_asset(pid, child["id"])
        self.assertIn("aid-child-v2", blocked)

    def test_retarget_duplicate_asset_contents_and_media_fallback(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            adb = os.path.join(tmp, "comfyui.db")
            old_dir = os.path.join(tmp, "Video")
            new_dir = os.path.join(tmp, "Projects", "EP02")
            os.makedirs(old_dir, exist_ok=True)
            os.makedirs(new_dir, exist_ok=True)
            old_path = os.path.join(old_dir, "clip.mp4")
            old_lower = os.path.join(tmp, "video", "clip.mp4")
            new_path = os.path.join(new_dir, "Act01_Scn02_Clip001_v1.mp4")
            with open(new_path, "wb") as f:
                f.write(b"mp4")

            con = sqlite3.connect(adb)
            con.executescript(
                """
                CREATE TABLE asset_contents (id TEXT PRIMARY KEY, path TEXT, size_bytes INTEGER, mtime_ns INTEGER, is_missing INTEGER DEFAULT 0);
                CREATE UNIQUE INDEX uq_asset_contents_path_live ON asset_contents (path) WHERE is_missing = 0;
                CREATE TABLE assets (id TEXT PRIMARY KEY, name TEXT, mime_type TEXT, content_id TEXT, user_metadata TEXT, system_metadata TEXT, job_id TEXT, created_at TEXT, updated_at TEXT);
                """
            )
            con.execute("INSERT INTO asset_contents VALUES ('c_old', ?, 3, 1, 1)", (old_lower,))
            con.execute("INSERT INTO asset_contents VALUES ('c_live', ?, 3, 2, 0)", (old_path,))
            con.execute("INSERT INTO assets (id, name, mime_type, content_id) VALUES ('a1', 'clip.mp4', 'video/mp4', 'c_live')")
            con.commit()
            con.close()

            prev_env = os.environ.get("WAXA_ASSETS_DB")
            os.environ["WAXA_ASSETS_DB"] = adb
            try:
                ok = studio_db._retarget_asset_path_in_db(old_path, new_path, asset_id="a1")
                self.assertTrue(ok)
                con2 = sqlite3.connect(adb)
                row = con2.execute(
                    "SELECT ac.path, ac.is_missing, a.name FROM assets a JOIN asset_contents ac ON ac.id=a.content_id WHERE a.id='a1'"
                ).fetchone()
                con2.close()
                self.assertEqual(row[0], os.path.abspath(new_path))
                self.assertEqual(row[1], 0)
                self.assertEqual(row[2], "Act01_Scn02_Clip001_v1.mp4")

                # Also verify resolve_media_map falls back to studio asset_paths when comfyui.db has stale non-existent path
                con3 = sqlite3.connect(adb)
                con3.execute("UPDATE asset_contents SET path = ? WHERE id = 'c_live'", (old_path,))
                con3.commit()
                con3.close()
                studio_db._record_asset_paths({"a1": new_path})
                resolved = studio_db.resolve_media_map(["a1"])["a1"]
                self.assertFalse(resolved["missing"])
                self.assertEqual(resolved["path"], os.path.abspath(new_path))
            finally:
                if prev_env is None:
                    os.environ.pop("WAXA_ASSETS_DB", None)
                else:
                    os.environ["WAXA_ASSETS_DB"] = prev_env

    def test_scan_and_confirm_cuts_directory_groups_versions_and_bgm(self) -> None:
        proj = studio_db.create_project({"title": "CutScanTest"})
        pid = proj["id"]
        ep_id = proj["episodes"][0]["id"]
        with tempfile.TemporaryDirectory() as tmp:
            cuts_dir = os.path.join(tmp, "Projects", "CutScanTest", "EP01_第一集", "Cuts")
            os.makedirs(cuts_dir, exist_ok=True)
            for fname in ("cut_v1.mp4", "cut_v2.mp4", "standalone.mov", "theme_bgm.mp3"):
                with open(os.path.join(cuts_dir, fname), "wb") as f:
                    f.write(b"media")

            id_map = {
                "cut_v1.mp4": "aid-cut-v1",
                "cut_v2.mp4": "aid-cut-v2",
                "standalone.mov": "aid-standalone",
                "theme_bgm.mp3": "aid-bgm-1",
            }
            scan = studio_db.scan_episode_cuts_directory(
                pid,
                ep_id,
                output_root=tmp,
                asset_resolver=lambda p: id_map[os.path.basename(p)],
            )
            self.assertEqual(len(scan["video_groups"]), 2)
            self.assertEqual(len(scan["audio_files"]), 1)
            cut_grp = next(g for g in scan["video_groups"] if g["group_key"] == "cut")
            self.assertEqual([v["version"] for v in cut_grp["versions"]], [1, 2])
            self.assertEqual(cut_grp["latest"]["asset_id"], "aid-cut-v2")

            confirmed = studio_db.confirm_scanned_cuts(
                pid,
                ep_id,
                [
                    {
                        "role": "cut",
                        "title": cut_grp["title"],
                        "asset_id": cut_grp["latest"]["asset_id"],
                        "asset_ids": [v["asset_id"] for v in cut_grp["versions"]],
                    },
                    {
                        "role": "bgm",
                        "title": scan["audio_files"][0]["title"],
                        "asset_id": scan["audio_files"][0]["asset_id"],
                    },
                ],
            )
            self.assertEqual(confirmed["imported_cuts"], 1)
            self.assertEqual(confirmed["imported_bgm"], 1)
            full = studio_db.get_project_full(pid, episode_id=ep_id)
            self.assertEqual(len(full["cuts"]), 1)
            self.assertEqual(full["cuts"][0]["output_asset_id"], "aid-cut-v2")
            bgm_cues = [c for c in full["audio_cues"] if c["role"] == "bgm"]
            self.assertEqual(len(bgm_cues), 1)
            self.assertEqual(bgm_cues[0]["asset_id"], "aid-bgm-1")

    def test_all_assets_scope_lists_and_resolves_plain_asset_id(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            assets_db = os.path.join(tmp, "assets.db")
            img_path = os.path.join(self.out_dir, "free_ref.png")
            with open(img_path, "wb") as f:
                f.write(b"pngdata")
            con = sqlite3.connect(assets_db)
            try:
                con.executescript(
                    """
                    CREATE TABLE asset_contents (
                        id TEXT PRIMARY KEY, path TEXT, is_missing INTEGER DEFAULT 0,
                        size_bytes INTEGER, mtime_ns INTEGER
                    );
                    CREATE TABLE assets (
                        id TEXT PRIMARY KEY, content_id TEXT, name TEXT, mime_type TEXT,
                        created_at TEXT, user_metadata TEXT, system_metadata TEXT, job_id TEXT
                    );
                    CREATE TABLE asset_tags (
                        asset_id TEXT, tag_name TEXT, origin TEXT, added_at TEXT
                    );
                    CREATE TABLE asset_info_meta (
                        asset_id TEXT PRIMARY KEY, preview_id TEXT
                    );
                    """
                )
                con.execute(
                    "INSERT INTO asset_contents (id, path, size_bytes, mtime_ns) VALUES ('c-free', ?, 7, 1)",
                    (img_path,),
                )
                con.execute(
                    "INSERT INTO assets (id, content_id, name, mime_type, created_at, user_metadata, job_id) VALUES ('aid-free-1', 'c-free', 'free_ref.png', 'image/png', '2026-12-22 00:00:00', ?, NULL)",
                    (json.dumps({"waxa_category": "character", "waxa_title": "Free Char"}),),
                )
                con.commit()
            finally:
                con.close()

            prev_env = os.environ.get("WAXA_ASSETS_DB")
            os.environ["WAXA_ASSETS_DB"] = assets_db
            try:
                items = studio_db.list_studio_assets_structured("无项目（全部资产）", media_kind="image")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["id"], "aid-free-1")
                self.assertEqual(items[0]["type"], "character")
                self.assertEqual(items[0]["name"], "free_ref.png")

                resolved = studio_db.resolve_studio_asset_media("无项目（全部资产）", "aid-free-1")
                self.assertEqual(resolved.get("asset_id"), "aid-free-1")
                self.assertEqual((resolved.get("media") or {}).get("path"), img_path)
            finally:
                if prev_env is None:
                    os.environ.pop("WAXA_ASSETS_DB", None)
                else:
                    os.environ["WAXA_ASSETS_DB"] = prev_env


if __name__ == "__main__":
    unittest.main(verbosity=2)
