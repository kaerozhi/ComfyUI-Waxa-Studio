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


if __name__ == "__main__":
    unittest.main(verbosity=2)
