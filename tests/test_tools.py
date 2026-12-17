"""Unit tests for Waxa Studio v0.8.4 Tools registry, workflow scanner & priority ordering."""

from __future__ import annotations

import binascii
import json
import os
import struct
import sys
import tempfile
import unittest

PACK_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

import studio_db  # noqa: E402
import studio_tools  # noqa: E402


def _make_png_with_prompt(path: str, prompt_obj: dict) -> None:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = binascii.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    text = b"prompt\x00" + json.dumps(prompt_obj, ensure_ascii=False).encode("utf-8")
    idat = b"\x78\x9c\x63\x60\x00\x00\x00\x02\x00\x01"
    with open(path, "wb") as fh:
        fh.write(sig + chunk(b"IHDR", ihdr) + chunk(b"tEXt", text) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def _make_safetensors_with_meta(path: str, meta: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    header = json.dumps({"__metadata__": meta}, ensure_ascii=False).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(header)) + header)


class StudioToolsPhase1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("WAXA_STUDIO_DB")
        os.environ["WAXA_STUDIO_DB"] = os.path.join(self._tmp.name, "studio.db")
        studio_db._INITIALIZED_PATH = None
        studio_db.ensure_init()

    def tearDown(self) -> None:
        if self._prev_db is None:
            os.environ.pop("WAXA_STUDIO_DB", None)
        else:
            os.environ["WAXA_STUDIO_DB"] = self._prev_db
        studio_db._INITIALIZED_PATH = None
        self._tmp.cleanup()

    def test_scan_json_and_png_workflows_and_reorder_and_remote_api(self) -> None:
        wf_root = os.path.join(self._tmp.name, "Workflows")
        img_dir = os.path.join(wf_root, "图片生成")
        vid_dir = os.path.join(wf_root, "视频生成")
        os.makedirs(img_dir, exist_ok=True)
        os.makedirs(vid_dir, exist_ok=True)

        api_graph = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "Moss\\moss_v1.safetensors"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "test"}},
            "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "char.safetensors"}},
            "4": {"class_type": "WaxaSaveImageToProject", "inputs": {}},
        }
        with open(os.path.join(img_dir, "moss_t2i.json"), "w", encoding="utf-8") as fh:
            json.dump(api_graph, fh, ensure_ascii=False)

        _make_png_with_prompt(
            os.path.join(img_dir, "krea2_preview.png"),
            {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "krea2_dev.safetensors"}}},
        )
        with open(os.path.join(vid_dir, "ui_only.json"), "w", encoding="utf-8") as fh:
            json.dump({"nodes": [{"id": 1, "type": "WanLoader"}], "links": []}, fh)

        studio_tools.save_tools_settings({"workflow_root": wf_root, "auto_scan_on_start": True})
        res = studio_tools.scan_workflows_directory()
        self.assertTrue(res["ok"])
        self.assertEqual(res["scanned"], 3)
        self.assertEqual(res["added"], 3)

        img_list = studio_tools.list_tools_workflows(capability="image_gen")
        self.assertEqual(len(img_list), 2)
        moss_wf = next(w for w in img_list if w["name"] == "moss_t2i")
        krea_wf = next(w for w in img_list if w["name"] == "krea2_preview")
        self.assertEqual(moss_wf["base_model"], "Moss")
        self.assertEqual(moss_wf["file_format"], "api_json")
        self.assertIn("prompts", moss_wf["slots"])
        self.assertIn("waxa_saves", moss_wf["slots"])
        self.assertEqual(krea_wf["base_model"], "Krea2")
        self.assertEqual(krea_wf["file_format"], "png_embedded")
        self.assertTrue(krea_wf["has_cover"])

        # Remote API creation masks API key
        suno = studio_tools.save_tool_entry({
            "capability": "audio_gen",
            "source_kind": "remote_api",
            "api_provider": "suno",
            "name": "Suno v4",
            "base_model": "Suno",
            "endpoint_url": "https://api.example.com/suno",
            "api_model": "chirp-v4",
            "api_key": "sk-secret-123456",
        })
        self.assertTrue(suno["has_key"])
        self.assertEqual(suno["key_hint"], "sk-...456")
        self.assertNotIn("api_key_enc", suno)

        # Reorder image_gen priority
        self.assertTrue(studio_tools.reorder_tools("image_gen", [krea_wf["id"], moss_wf["id"]]))
        reordered = studio_tools.list_tools_workflows(capability="image_gen")
        self.assertEqual([w["id"] for w in reordered], [krea_wf["id"], moss_wf["id"]])

    def test_lora_scan_scope_inheritance_and_base_model_character_recipes(self) -> None:
        wf_root = os.path.join(self._tmp.name, "Workflows")
        img_dir = os.path.join(wf_root, "图片生成")
        os.makedirs(img_dir, exist_ok=True)
        with open(os.path.join(img_dir, "moss_wf.json"), "w", encoding="utf-8") as fh:
            json.dump({"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "Moss/v1.safetensors"}}}, fh)
        with open(os.path.join(img_dir, "krea2_wf.json"), "w", encoding="utf-8") as fh:
            json.dump({"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "krea2.safetensors"}}}, fh)

        lora_root = os.path.join(self._tmp.name, "loras")
        _make_safetensors_with_meta(
            os.path.join(lora_root, "Turbo", "moss_turbo.safetensors"),
            {"ss_base_model_version": "Moss"},
        )
        _make_safetensors_with_meta(
            os.path.join(lora_root, "Realistic", "film_real.safetensors"),
            {"ss_base_model_version": "Moss"},
        )
        _make_safetensors_with_meta(
            os.path.join(lora_root, "Action", "walk_pose.safetensors"),
            {"ss_base_model_version": "Moss"},
        )
        _make_safetensors_with_meta(
            os.path.join(lora_root, "Characters", "Moss", "xiaowu_moss.safetensors"),
            {"ss_base_model_version": "Moss"},
        )
        with open(os.path.join(lora_root, "Characters", "Moss", "xiaowu_moss.civitai.info"), "w", encoding="utf-8") as fh:
            json.dump({"baseModel": "Moss", "trainedWords": ["xiaowu", "hanfu"]}, fh)
        _make_safetensors_with_meta(
            os.path.join(lora_root, "Characters", "Krea2", "xiaowu_krea2.safetensors"),
            {"ss_base_model_version": "Krea2"},
        )
        lora_root_2 = os.path.join(self._tmp.name, "loras_ssd")
        _make_safetensors_with_meta(
            os.path.join(lora_root_2, "Turbo", "fast_h3.safetensors"),
            {"ss_base_model_version": "MinimaxH3"},
        )
        with open(os.path.join(lora_root_2, "Turbo", "fast_h3.png"), "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde")
        with open(os.path.join(lora_root_2, "Turbo", "fast_h3.metadata.json"), "w", encoding="utf-8") as fh:
            json.dump({"model_name": "FastH3 4-Step", "base_model": "Unknown", "notes": "SSD H3 turbo", "tags": ["h3", "fast"]}, fh)

        studio_tools.save_tools_settings({"workflow_root": wf_root, "lora_root": f"{lora_root}\n{lora_root_2}"})
        studio_tools.scan_workflows_directory()
        lres = studio_tools.scan_loras_directory()
        self.assertTrue(lres["ok"])
        self.assertEqual(lres["scanned"], 6)
        self.assertEqual(len(lres["roots"]), 2)

        real_loras = studio_tools.list_tools_loras(category="realistic")
        self.assertEqual(len(real_loras), 1)
        action_loras = studio_tools.list_tools_loras(category="action")
        self.assertEqual(len(action_loras), 1)
        turbo_loras = studio_tools.list_tools_loras(category="turbo")
        self.assertEqual(len(turbo_loras), 2)
        h3_lora = next(l for l in turbo_loras if l["name"] == "fast_h3")
        self.assertTrue(h3_lora["has_cover"])
        self.assertEqual(h3_lora["meta"]["model_name"], "FastH3 4-Step")
        self.assertEqual(h3_lora["base_model"], "MinimaxH3")
        moss_chars = studio_tools.list_tools_loras(category="characters", base_model="Moss")
        self.assertEqual(len(moss_chars), 1)
        self.assertEqual(moss_chars[0]["trigger_words"], "xiaowu, hanfu")

        wfs = studio_tools.list_tools_workflows(capability="image_gen")
        moss_wf = next(w for w in wfs if w["base_model"] == "Moss")
        krea2_wf = next(w for w in wfs if w["base_model"] == "Krea2")

        proj = studio_db.create_project({"title": "ToolsResolveTest"})
        pid = proj["id"]
        ep_id = proj["episodes"][0]["id"]
        char_sa = studio_db.create_studio_asset(pid, {"type": "character", "name": "小吴"})

        studio_tools.save_asset_lora_recipe({
            "studio_asset_id": char_sa["id"],
            "base_model": "Moss",
            "loras": [{"lora_id": moss_chars[0]["id"], "name": "xiaowu_moss", "model_weight": 0.85}],
            "trigger_words": "xiaowu, hanfu",
        })
        studio_tools.save_asset_lora_recipe({
            "studio_asset_id": char_sa["id"],
            "base_model": "Krea2",
            "loras": [{"lora_id": "k2", "name": "xiaowu_krea2", "model_weight": 0.9}],
            "trigger_words": "xiaowu_k2",
        })

        # Global binds Moss + accel; Project binds style; Episode overrides to Krea2
        studio_tools.save_scope_binding({
            "scope_type": "global",
            "capability": "image_gen",
            "workflow_id": moss_wf["id"],
            "accel_loras": [{"name": "moss_turbo", "weight": 1.0}],
        })
        studio_tools.save_scope_binding({
            "scope_type": "project",
            "scope_id": pid,
            "capability": "image_gen",
            "style_loras": [{"name": "film_real", "weight": 0.6}],
        })
        # Without episode workflow override: inherits Global (Moss) + Project (style) + Global (accel)
        res_proj = studio_tools.resolve_effective_tools(
            "image_gen", project_id=pid, episode_id=ep_id, studio_asset_ids=[char_sa["id"]]
        )
        self.assertEqual(res_proj["selected_workflow"]["id"], moss_wf["id"])
        self.assertEqual(res_proj["workflow_source"], "global")
        self.assertEqual(res_proj["default_loras"]["accel_source"], "global")
        self.assertEqual(res_proj["default_loras"]["style_source"], "project")
        self.assertEqual(len(res_proj["character_recipes"]), 1)
        self.assertEqual(res_proj["character_recipes"][0]["base_model"], "Moss")

        # Episode overrides workflow to Krea2 -> character recipe switches strictly to Krea2
        studio_tools.save_scope_binding({
            "scope_type": "episode",
            "scope_id": ep_id,
            "capability": "image_gen",
            "workflow_id": krea2_wf["id"],
        })
        res_ep = studio_tools.resolve_effective_tools(
            "image_gen", project_id=pid, episode_id=ep_id, studio_asset_ids=[char_sa["id"]]
        )
        self.assertEqual(res_ep["selected_workflow"]["id"], krea2_wf["id"])
        self.assertEqual(res_ep["workflow_source"], "episode")
        self.assertEqual(len(res_ep["character_recipes"]), 1)
        self.assertEqual(res_ep["character_recipes"][0]["base_model"], "Krea2")

    def test_auto_extract_character_recipe_from_generation_metadata(self) -> None:
        from unittest import mock

        wf_root = os.path.join(self._tmp.name, "wf2")
        os.makedirs(os.path.join(wf_root, "图片生成"), exist_ok=True)
        with open(os.path.join(wf_root, "图片生成", "moss.json"), "w", encoding="utf-8") as fh:
            json.dump({"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "moss.safetensors"}}}, fh)
        studio_tools.save_tools_settings({"workflow_root": wf_root})
        studio_tools.scan_workflows_directory()
        moss_wf = studio_tools.list_tools_workflows(capability="image_gen")[0]
        studio_tools.save_scope_binding({"scope_type": "global", "capability": "image_gen", "workflow_id": moss_wf["id"]})

        proj = studio_db.create_project({"title": "AutoRecipeTest"})
        char_sa = studio_db.create_studio_asset(
            proj["id"],
            {"type": "character", "name": "自动提取角色", "active_asset_id": "asset_fake_123"},
        )
        fake_meta = {
            "resources": [
                {"type": "checkpoint", "name": "Moss\\pornmasterMoss_v1.safetensors"},
                {"type": "lora", "name": "Moss\\Turbo\\fast_step.safetensors", "weight": 1.0},
                {"type": "lora", "name": "Moss\\characters\\xiaowu_moss.safetensors", "weight": 0.85},
            ]
        }
        import assets_query
        with mock.patch.object(assets_query, "_meta_sync", return_value=fake_meta):
            extracted = studio_tools.extract_character_recipes_from_asset(char_sa["id"])
            self.assertEqual(len(extracted), 1)
            self.assertEqual(extracted[0]["base_model"], "Moss")
            self.assertEqual(extracted[0]["loras"][0]["name"], "xiaowu_moss")
            self.assertAlmostEqual(extracted[0]["loras"][0]["model_weight"], 0.85)

            resolved = studio_tools.resolve_effective_tools(
                "image_gen", project_id=proj["id"], studio_asset_ids=[char_sa["id"]]
            )
            self.assertEqual(len(resolved["character_recipes"]), 1)
            self.assertEqual(resolved["character_recipes"][0]["source"], "auto_extracted")

    def test_move_and_copy_studio_asset_between_projects_and_episodes(self) -> None:
        p1 = studio_db.create_project({"title": "SrcProj"})
        p2 = studio_db.create_project({"title": "DstProj"})
        ep2 = p2["episodes"][0]["id"]
        sa = studio_db.create_studio_asset(p1["id"], {"type": "character", "name": "可移动角色", "active_asset_id": "a_1"})
        studio_tools.save_asset_lora_recipe({
            "studio_asset_id": sa["id"],
            "base_model": "Moss",
            "loras": [{"name": "c_moss", "model_weight": 0.9}],
        })
        copied = studio_db.copy_studio_asset(p1["id"], sa["id"], p2["id"], ep2)
        self.assertNotEqual(copied["id"], sa["id"])
        p2_data = studio_db.get_project_full(p2["id"])
        self.assertTrue(any(a["id"] == copied["id"] and a["episode_id"] == ep2 for a in p2_data["assets"]))
        self.assertEqual(len(studio_tools.list_asset_lora_recipes(copied["id"])), 1)
        self.assertTrue(any(a["id"] == sa["id"] for a in studio_db.get_project_full(p1["id"])["assets"]))

        moved = studio_db.move_studio_asset(p1["id"], sa["id"], p2["id"], "")
        self.assertEqual(moved["project_id"], p2["id"])
        self.assertFalse(any(a["id"] == sa["id"] for a in studio_db.get_project_full(p1["id"])["assets"]))
        self.assertTrue(any(a["id"] == sa["id"] and a["episode_id"] == "" for a in studio_db.get_project_full(p2["id"])["assets"]))

    def test_long_take_link_unlink_and_singleton_cleanup(self) -> None:
        p = studio_db.create_project({"title": "LongTakeTest"})
        ep_id = p["episodes"][0]["id"]
        s1 = studio_db.create_shot(p["id"], ep_id, {"title": "Shot 1"})
        s2 = studio_db.create_shot(p["id"], ep_id, {"title": "Shot 2"})
        s3 = studio_db.create_shot(p["id"], ep_id, {"title": "Shot 3"})
        s4 = studio_db.create_shot(p["id"], ep_id, {"title": "Shot 4"})

        res1 = studio_db.link_long_take(p["id"], ep_id, s1["id"], s2["id"])
        gid = res1["long_take_group_id"]
        self.assertTrue(gid.startswith("lt_"))
        studio_db.link_long_take(p["id"], ep_id, s2["id"], s3["id"])
        studio_db.link_long_take(p["id"], ep_id, s3["id"], s4["id"])

        full = studio_db.get_project_full(p["id"], episode_id=ep_id)
        gids = [s["long_take_group_id"] for s in full["shots"]]
        self.assertEqual(gids, [gid, gid, gid, gid])

        # Unlink between s2 and s3 -> (s1, s2) keep gid, (s3, s4) get a new gid
        studio_db.unlink_long_take(p["id"], ep_id, s2["id"], s3["id"])
        full2 = studio_db.get_project_full(p["id"], episode_id=ep_id)
        gids2 = [s["long_take_group_id"] for s in full2["shots"]]
        self.assertEqual(gids2[0], gid)
        self.assertEqual(gids2[1], gid)
        self.assertTrue(gids2[2].startswith("lt_") and gids2[2] != gid)
        self.assertEqual(gids2[2], gids2[3])

        # Unlink between s1 and s2 -> both are singletons so both cleared to ''
        studio_db.unlink_long_take(p["id"], ep_id, s1["id"], s2["id"])
        full3 = studio_db.get_project_full(p["id"], episode_id=ep_id)
        gids3 = [s["long_take_group_id"] for s in full3["shots"]]
        self.assertEqual(gids3[:2], ["", ""])


if __name__ == "__main__":
    unittest.main(verbosity=2)
