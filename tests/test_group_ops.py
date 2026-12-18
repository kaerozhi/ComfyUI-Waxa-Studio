"""Offline tests for group-level timeline operations: dissolve / archive / delete / subset XML / place after shot."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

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


def _shots_by_id(full):
    return {s["id"]: s for s in full["shots"]}


class GroupOpsTests(unittest.TestCase):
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

    def _make_project(self, spec):
        proj = studio_db.create_project({"title": "组操作测试"})
        ep_id = proj["episodes"][0]["id"]
        shots = []
        for act, scene, title, prompt, asset in spec:
            shots.append(
                studio_db.create_shot(
                    proj["id"],
                    ep_id,
                    {
                        "act": act,
                        "scene": scene,
                        "title": title,
                        "prompt": prompt or "",
                        "asset_id": asset or "",
                    },
                )
            )
        return proj, ep_id, shots

    def test_dissolve_scene_merges_into_previous_and_renumbers(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "", ""),
            ("第一幕", "SCN 1", "镜头 2", "", ""),
            ("第一幕", "SCN 2", "镜头 3", "", ""),
            ("第一幕", "SCN 2", "镜头 4", "", ""),
        ]
        proj, ep_id, shots = self._make_project(spec)
        res = studio_db.dissolve_group(proj["id"], ep_id, "scene", "第一幕", "SCN 2")
        self.assertTrue(res["ok"])
        full = studio_db.get_project_full(proj["id"])
        active = [s for s in full["shots"] if s["lifecycle"] != "archived"]
        self.assertEqual(len(active), 4)
        self.assertTrue(all(s["scene"] == "SCN 1" for s in active))

    def test_dissolve_first_group_returns_no_previous_group(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "", ""),
            ("第二幕", "SCN 1", "镜头 2", "", ""),
        ]
        proj, ep_id, _ = self._make_project(spec)
        res = studio_db.dissolve_group(proj["id"], ep_id, "act", "第一幕", "SCN 1")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "no_previous_group")

    def test_dissolve_act_merges_acts(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "", ""),
            ("第二幕", "SCN 1", "镜头 2", "", ""),
            ("第二幕", "SCN 1", "镜头 3", "", ""),
        ]
        proj, ep_id, _ = self._make_project(spec)
        res = studio_db.dissolve_group(proj["id"], ep_id, "act", "第二幕", "SCN 1")
        self.assertTrue(res["ok"])
        full = studio_db.get_project_full(proj["id"])
        active = [s for s in full["shots"] if s["lifecycle"] != "archived"]
        self.assertEqual(len(active), 3)
        self.assertTrue(all(s["act"] == "第一幕" for s in active))

    def test_archive_group_archives_edited_and_drops_pristine(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "一段独白", ""),  # 被改过 -> 归档
            ("第一幕", "SCN 1", "镜头 2", "", ""),  # 初始空占位 -> 删除
        ]
        proj, ep_id, shots = self._make_project(spec)
        res = studio_db.archive_group(proj["id"], ep_id, "scene", "第一幕", "SCN 1")
        self.assertEqual(res["archived"], 1)
        self.assertEqual(res["deleted"], 1)
        full = studio_db.get_project_full(proj["id"])
        by_id = _shots_by_id(full)
        self.assertIn(shots[0]["id"], by_id)
        self.assertEqual(by_id[shots[0]["id"]]["lifecycle"], "archived")
        self.assertNotIn(shots[1]["id"], by_id)

    def test_delete_group_removes_all_shots(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "独白", ""),
            ("第一幕", "SCN 1", "镜头 2", "", ""),
            ("第一幕", "SCN 2", "镜头 3", "", ""),
        ]
        proj, ep_id, shots = self._make_project(spec)
        removed = studio_db.delete_group(proj["id"], ep_id, "scene", "第一幕", "SCN 1")
        self.assertEqual(removed, 2)
        full = studio_db.get_project_full(proj["id"])
        by_id = _shots_by_id(full)
        self.assertNotIn(shots[0]["id"], by_id)
        self.assertNotIn(shots[1]["id"], by_id)
        self.assertIn(shots[2]["id"], by_id)

    def test_export_xml_filters_by_act_and_scene(self):
        spec = [
            ("第一幕", "SCN 1", "甲", "", ""),
            ("第一幕", "SCN 1", "乙", "", ""),
            ("第一幕", "SCN 2", "丙", "", ""),
            ("第二幕", "SCN 1", "丁", "", ""),
        ]
        proj, ep_id, _ = self._make_project(spec)
        all_res = studio_nle.export_fcp7_xmeml(proj["id"], ep_id, fps=24)
        self.assertTrue(all_res["ok"])
        self.assertEqual(all_res["clip_count"], 4)

        act_res = studio_nle.export_fcp7_xmeml(proj["id"], ep_id, fps=24, act="第一幕")
        self.assertEqual(act_res["clip_count"], 3)

        scn_res = studio_nle.export_fcp7_xmeml(proj["id"], ep_id, fps=24, act="第一幕", scene="SCN 2")
        self.assertEqual(scn_res["clip_count"], 1)

    def test_place_after_shot_merge_into_target_group(self):
        spec = [
            ("第一幕", "SCN 1", "甲", "", ""),
            ("第一幕", "SCN 1", "乙", "", ""),
            ("第一幕", "SCN 2", "丙", "", ""),
            ("第一幕", "SCN 2", "丁", "", ""),
        ]
        proj, ep_id, shots = self._make_project(spec)
        jia, yi, bing, ding = shots
        studio_db.place_shots(
            proj["id"],
            ep_id,
            [bing["id"]],
            "第一幕",
            "SCN 1",
            1,
            mode="move",
            after_shot_id=yi["id"],
            split_new_group=False,
            split_level="scene",
        )
        full = studio_db.get_project_full(proj["id"])
        by_id = _shots_by_id(full)
        self.assertEqual(by_id[bing["id"]]["scene"], "SCN 1")
        self.assertEqual(by_id[ding["id"]]["scene"], "SCN 2")

    def test_dissolve_unknown_group_returns_group_not_found(self):
        spec = [
            ("第一幕", "SCN 1", "甲", "", ""),
            ("第一幕", "SCN 2", "乙", "", ""),
        ]
        proj, ep_id, _ = self._make_project(spec)
        res = studio_db.dissolve_group(proj["id"], ep_id, "scene", "第一幕", "SCN 9")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "group_not_found")

    def test_archive_pristine_only_group_deletes_all(self):
        spec = [
            ("第一幕", "SCN 1", "镜头 1", "", ""),
            ("第一幕", "SCN 1", "镜头 2", "", ""),
        ]
        proj, ep_id, shots = self._make_project(spec)
        res = studio_db.archive_group(proj["id"], ep_id, "scene", "第一幕", "SCN 1")
        self.assertEqual(res["archived"], 0)
        self.assertEqual(res["deleted"], 2)
        full = studio_db.get_project_full(proj["id"])
        active_ids = {s["id"] for s in full["shots"] if s["lifecycle"] != "archived"}
        self.assertNotIn(shots[0]["id"], active_ids)
        self.assertNotIn(shots[1]["id"], active_ids)

    def test_delete_unknown_group_returns_zero(self):
        spec = [("第一幕", "SCN 1", "甲", "", "")]
        proj, ep_id, _ = self._make_project(spec)
        removed = studio_db.delete_group(proj["id"], ep_id, "scene", "第一幕", "SCN 9")
        self.assertEqual(removed, 0)

    def test_export_xml_act_with_no_match_is_empty(self):
        spec = [("第一幕", "SCN 1", "甲", "", "")]
        proj, ep_id, _ = self._make_project(spec)
        res = studio_nle.export_fcp7_xmeml(proj["id"], ep_id, fps=24, act="第三幕")
        self.assertFalse(res["ok"])
        self.assertIn("error", res)

    def test_place_after_shot_split_new_group(self):
        spec = [
            ("第一幕", "SCN 1", "甲", "", ""),
            ("第一幕", "SCN 1", "乙", "", ""),
            ("第一幕", "SCN 2", "丙", "", ""),
            ("第一幕", "SCN 2", "丁", "", ""),
        ]
        proj, ep_id, shots = self._make_project(spec)
        jia, yi, bing, ding = shots
        studio_db.place_shots(
            proj["id"],
            ep_id,
            [bing["id"]],
            "第一幕",
            "SCN 1",
            1,
            mode="move",
            after_shot_id=yi["id"],
            split_new_group=True,
            split_level="scene",
        )
        full = studio_db.get_project_full(proj["id"])
        by_id = _shots_by_id(full)
        # 独立成组后，丙不再留在 SCN 1，且与丁同属切出的新场景。
        self.assertNotEqual(by_id[bing["id"]]["scene"], "SCN 1")
        self.assertEqual(by_id[bing["id"]]["scene"], by_id[ding["id"]]["scene"])
        # 顺序：甲 -> 乙 -> 丙 -> 丁
        ordered = sorted(full["shots"], key=lambda s: s["timeline_order"])
        self.assertEqual([s["id"] for s in ordered], [jia["id"], yi["id"], bing["id"], ding["id"]])


if __name__ == "__main__":
    unittest.main()
