"""Logic tests for the Civitai publish bridge.

Run with the ComfyUI venv so ``folder_paths`` and Pillow are importable:

    & "D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe" -X utf8 test_civitai_publish.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo


PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

spec = importlib.util.spec_from_file_location(
    "waxa_civitai_publish", PACK_DIR / "civitai_publish.py"
)
assert spec and spec.loader
civitai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(civitai)


class ParsingTests(unittest.TestCase):
    def test_mask_key_keeps_ends(self):
        self.assertEqual(civitai._mask_key(""), "")
        self.assertEqual(civitai._mask_key("short"), "•••••")
        masked = civitai._mask_key("abcd1234567890wxyz")
        self.assertTrue(masked.startswith("abcd"))
        self.assertTrue(masked.endswith("wxyz"))
        self.assertNotIn("1234567890", masked)

    def test_parse_json_response(self):
        parsed = civitai._parse_mcp_body(
            '{"jsonrpc":"2.0","result":{"ok":true}}', "application/json"
        )
        self.assertTrue(parsed["result"]["ok"])

    def test_parse_sse_response(self):
        body = (
            "event: message\n"
            'data: {"jsonrpc":"2.0","method":"notifications/message"}\n\n'
            "event: message\n"
            'data: {"jsonrpc":"2.0","result":{"ok":true}}\n\n'
        )
        parsed = civitai._parse_mcp_body(body, "text/event-stream")
        self.assertTrue(parsed["result"]["ok"])

    def test_sse_parser_handles_split_chunks(self):
        parser = civitai._SSEParser()
        self.assertEqual(parser.feed(b"event: message\n"), [])
        self.assertEqual(parser.feed(b'data: {"jsonrpc":"2.0","met'), [])
        self.assertEqual(parser.feed(b'hod":"tools"}\n\n'), [])
        first = parser.feed(
            b'data: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\r\n\r\n'
        )
        self.assertEqual(first[0]["id"], 7)
        self.assertTrue(first[0]["result"]["ok"])
        self.assertEqual(parser.feed(None), [])

    def test_tool_payload_prefers_structured_content(self):
        payload = civitai._tool_payload(
            {"structuredContent": {"uuid": "abc"}, "content": []}
        )
        self.assertEqual(payload, {"uuid": "abc"})

    def test_tool_payload_falls_back_to_text_json(self):
        payload = civitai._tool_payload(
            {"content": [{"type": "text", "text": '{"uuid":"xyz"}'}]}
        )
        self.assertEqual(payload, {"uuid": "xyz"})

    def test_extract_uuid_from_structured_or_text(self):
        uuid = "123e4567-e89b-12d3-a456-426614174000"
        self.assertEqual(civitai._extract_uuid({"uuid": uuid}), uuid)
        self.assertEqual(
            civitai._extract_uuid({"text": f"Uploaded. UUID: {uuid}"}), uuid
        )

    def test_extract_post(self):
        post_id, url = civitai._extract_post(
            {"post": {"id": 42, "url": "https://civitai.com/posts/42"}}
        )
        self.assertEqual(post_id, 42)
        self.assertEqual(url, "https://civitai.com/posts/42")

    def test_tool_error_classification(self):
        error = civitai._tool_error(
            "user.getSelfStatus: Please use the public API instead"
        )
        # Civitai's whoami tool is broken independently of the key, so this
        # must not be reported as an invalid key.
        self.assertEqual(error.code, "whoami_unavailable")
        self.assertEqual(
            civitai._tool_error("account is not onboarded").code,
            "onboarding_required",
        )
        self.assertEqual(
            civitai._tool_error("missing MediaWrite scope").code,
            "missing_scope",
        )

    def test_clean_tags(self):
        self.assertEqual(
            civitai._clean_tags("#comfyui,  portrait，comfyui,, "),
            ["comfyui", "portrait"],
        )

    def test_split_parameters(self):
        prompt, negative, details = civitai._split_parameters(
            "a cat\nNegative prompt: blurry\nSteps: 20, Seed: 1"
        )
        self.assertEqual(prompt, "a cat")
        self.assertEqual(negative, "blurry")
        self.assertTrue(details.startswith("Steps: 20"))

        prompt, negative, details = civitai._split_parameters("just a prompt")
        self.assertEqual((prompt, negative, details), ("just a prompt", "", ""))

    def test_build_parameters_from_comfy_prompt(self):
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple",
                  "inputs": {"ckpt_name": "sd_xl_base.safetensors"}},
            "2": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": "a cat, masterpiece", "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": "blurry", "clip": ["1", 1]}},
            "4": {"class_type": "KSampler", "inputs": {
                "seed": 42, "steps": 20, "cfg": 7.0,
                "sampler_name": "euler", "scheduler": "normal",
                "denoise": 1.0, "model": ["1", 0],
                "positive": ["2", 0], "negative": ["3", 0],
                "latent_image": ["5", 0],
            }},
            "5": {"class_type": "EmptyLatentImage",
                  "inputs": {"width": 512, "height": 768, "batch_size": 1}},
        }
        prompt, negative, details = civitai._build_from_prompt(
            json.dumps(graph), 512, 768
        )
        self.assertEqual(prompt, "a cat, masterpiece")
        self.assertEqual(negative, "blurry")
        self.assertTrue(details.startswith("Steps: 20"))
        self.assertIn("Seed: 42", details)
        self.assertIn("Size: 512x768", details)
        self.assertIn("Model: sd_xl_base.safetensors", details)

    def test_boolean_coercion(self):
        self.assertTrue(civitai._as_bool("true", default=False))
        self.assertFalse(civitai._as_bool("0", default=True))
        self.assertTrue(civitai._as_bool(None, default=True))

    def test_proxy_attempts_fall_back_to_direct(self):
        keys = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                "ALL_PROXY", "all_proxy")
        saved = {key: os.environ.get(key) for key in keys}
        try:
            for key in keys:
                os.environ.pop(key, None)
            os.environ["HTTPS_PROXY"] = "http://127.0.0.1:7890"
            attempts = civitai._proxy_attempts("")
            self.assertEqual(len(attempts), 2)
            self.assertTrue(attempts[0][1])  # trust_env -> system proxy
            self.assertEqual(attempts[1][:2], (None, False))  # direct
            self.assertEqual(civitai._proxy_attempts("none"), [(None, False, "直连")])
            self.assertEqual(
                civitai._proxy_attempts("http://127.0.0.1:1080")[0][0],
                "http://127.0.0.1:1080",
            )
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_normalize_proxy_rejects_unknown_scheme(self):
        with self.assertRaises(civitai.CivitaiError):
            civitai._normalize_proxy("ftp://example.com")


class ImageTests(unittest.TestCase):
    def test_small_png_is_sent_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "small.png"
            Image.new("RGB", (8, 8), (255, 0, 0)).save(path, "PNG")
            data, content_type, width, height, note = civitai._prepare_image(
                str(path)
            )
            self.assertEqual(content_type, "image/png")
            self.assertEqual((width, height), (8, 8))
            self.assertEqual(note, "")
            self.assertEqual(data, path.read_bytes())

    def test_oversized_png_is_reencoded_and_scaled(self):
        original_limit = civitai.MAX_UPLOAD_BYTES
        civitai.MAX_UPLOAD_BYTES = 16 * 1024
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "noise.png"
                noise = Image.frombytes(
                    "RGB", (512, 512), os.urandom(512 * 512 * 3)
                )
                noise.save(path, "PNG")
                self.assertGreater(path.stat().st_size, civitai.MAX_UPLOAD_BYTES)

                data, content_type, width, height, note = (
                    civitai._prepare_image(str(path))
                )
                self.assertEqual(content_type, "image/jpeg")
                self.assertLessEqual(len(data), civitai.MAX_UPLOAD_BYTES)
                self.assertLess(width, 512)
                self.assertLess(height, 512)
                self.assertIn("压缩", note)
        finally:
            civitai.MAX_UPLOAD_BYTES = original_limit

    def test_non_civitai_format_is_converted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plain.bmp"
            Image.new("RGB", (16, 16), (0, 128, 255)).save(path, "BMP")
            data, content_type, width, height, note = civitai._prepare_image(
                str(path)
            )
            self.assertEqual(content_type, "image/jpeg")
            self.assertEqual((width, height), (16, 16))
            self.assertIn("JPEG", note)
            self.assertTrue(data.startswith(b"\xff\xd8"))


class PathTests(unittest.TestCase):
    def test_rejects_traversal(self):
        with self.assertRaises(civitai.CivitaiError):
            civitai._resolve_asset_path("..\\..\\secret.png", "", "output")

    def test_rejects_unknown_type(self):
        with self.assertRaises(civitai.CivitaiError):
            civitai._resolve_asset_path("x.png", "", "models")


class EmbeddingTests(unittest.TestCase):
    def make_png(self, directory):
        path = Path(directory) / "source.png"
        info = PngInfo()
        info.add_text(
            "parameters",
            "a cat\nNegative prompt: blurry\nSteps: 20, Seed: 1, Size: 64x64",
        )
        info.add_text("prompt", json.dumps({"1": {"class_type": "KSampler"}}))
        info.add_text("workflow", json.dumps({"nodes": [], "links": []}))
        Image.new("RGB", (64, 64), (12, 34, 56)).save(path, pnginfo=info)
        return path

    def test_flags_control_embedded_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_png(directory)
            data = path.read_bytes()
            result, embedded, notes = civitai._embed_png_metadata(
                data, data, 64, 64,
                {"embed_metadata": True, "embed_prompt": True,
                 "embed_workflow": False},
            )
            chunks = civitai._png_text_map(result)
            self.assertIn("parameters", chunks)
            self.assertNotIn("prompt", chunks)
            self.assertNotIn("workflow", chunks)
            self.assertIn("Negative prompt: blurry", chunks["parameters"])
            self.assertIn("Steps: 20", chunks["parameters"])
            self.assertEqual(sorted(embedded), ["metadata", "prompt"])
            self.assertEqual(notes, [])

            # Still a valid PNG with the same pixels.
            out = Path(directory) / "out.png"
            out.write_bytes(result)
            with Image.open(out) as image:
                self.assertEqual(image.size, (64, 64))
                self.assertEqual(image.getpixel((0, 0)), (12, 34, 56))

    def test_workflow_toggle_keeps_comfy_graphs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_png(directory)
            data = path.read_bytes()
            result, embedded, _ = civitai._embed_png_metadata(
                data, data, 64, 64,
                {"embed_metadata": False, "embed_prompt": False,
                 "embed_workflow": True},
            )
            chunks = civitai._png_text_map(result)
            self.assertNotIn("parameters", chunks)
            self.assertIn("prompt", chunks)
            self.assertIn("workflow", chunks)
            self.assertEqual(embedded, ["workflow"])

    def test_prompt_only_block_still_looks_like_a1111(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_png(directory)
            data = path.read_bytes()
            result, embedded, _ = civitai._embed_png_metadata(
                data, data, 64, 64,
                {"embed_metadata": False, "embed_prompt": True,
                 "embed_workflow": False},
            )
            text = civitai._png_text_map(result)["parameters"]
            self.assertEqual(text, "a cat\nNegative prompt: blurry\n"
                                   "Steps: 0, Size: 64x64")
            self.assertEqual(embedded, ["prompt"])

    def test_all_off_strips_existing_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_png(directory)
            data = path.read_bytes()
            result, embedded, _ = civitai._embed_png_metadata(
                data, data, 64, 64,
                {"embed_metadata": False, "embed_prompt": False,
                 "embed_workflow": False},
            )
            chunks = civitai._png_text_map(result)
            for key in civitai.MANAGED_PNG_TEXT_KEYS:
                self.assertNotIn(key, chunks)
            self.assertEqual(embedded, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
