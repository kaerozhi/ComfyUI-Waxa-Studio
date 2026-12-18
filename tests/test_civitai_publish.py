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
import types
import unittest
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo


PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

# Synthetic package so the split submodule relative imports resolve without
# installing the pack (same loader pattern as test_assets_query / test_organize).
pkg = types.ModuleType("waxa_test_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_test_pkg"] = pkg

spec = importlib.util.spec_from_file_location(
    "waxa_test_pkg.civitai_publish", PACK_DIR / "civitai_publish.py"
)
assert spec and spec.loader
civitai = importlib.util.module_from_spec(spec)
sys.modules["waxa_test_pkg.civitai_publish"] = civitai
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

    def test_build_parameters_from_modern_comfy_graph(self):
        graph = {
            "1": {"class_type": "KSampler", "inputs": {
                "seed": ["10", 0], "steps": ["11", 0], "cfg": ["12", 0],
                "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                "model": ["30", 0], "positive": ["20", 0],
                "negative": ["21", 0],
            }},
            "10": {"class_type": "AUSBOSS_NODES_Seed",
                   "inputs": {"seed": 638829483220291}},
            "11": {"class_type": "LazySwitchKJ", "inputs": {
                "switch": True, "on_true": ["13", 0], "on_false": ["14", 0],
            }},
            "13": {"class_type": "INTConstant", "inputs": {"value": 10}},
            "14": {"class_type": "INTConstant", "inputs": {"value": 50}},
            "12": {"class_type": "LazySwitchKJ", "inputs": {
                "switch": True, "on_true": ["15", 0], "on_false": ["16", 0],
            }},
            "15": {"class_type": "FloatConstant", "inputs": {"value": 1.0}},
            "16": {"class_type": "FloatConstant", "inputs": {"value": 3.5}},
            "20": {"class_type": "CLIPTextEncode",
                   "inputs": {"text": ["22", 0], "clip": ["30", 1]}},
            "21": {"class_type": "CLIPTextEncode",
                   "inputs": {"text": ["23", 0], "clip": ["30", 1]}},
            "22": {"class_type": "JoinStringMulti", "inputs": {
                "inputcount": 4, "delimiter": "",
                "string_1": ["24", 1], "string_2": ["25", 0],
                "string_4": ["26", 0],
            }},
            "24": {"class_type": "Prompt (LoraManager)", "inputs": {
                "text": "", "clip": ["30", 1], "trigger_words1": ["30", 2],
            }},
            "25": {"class_type": "PreviewAny",
                   "inputs": {"source": ["27", 0]}},
            "26": {"class_type": "MOSSImageLayoutPrompt", "inputs": {
                "prompt": "", "element": ["29", 2],
                "width": 512, "height": 512,
            }},
            "27": {"class_type": "ComfySwitchNode", "inputs": {
                "switch": False, "on_true": ["28", 0],
                "on_false": ["31", 0],
            }},
            "31": {"class_type": "ComfySwitchNode", "inputs": {
                "switch": False, "on_true": ["28", 0],
                "on_false": ["32", 0],
            }},
            "32": {"class_type": "PrimitiveStringMultiline",
                   "inputs": {"value": "a cinematic portrait"}},
            "28": {"class_type": "PrimitiveStringMultiline",
                   "inputs": {"value": "unused generated prompt"}},
            "23": {"class_type": "PrimitiveStringMultiline",
                   "inputs": {"value": "lowres, bad hands"}},
            "30": {"class_type": "Lora Loader (LoraManager)", "inputs": {
                "text": "<lora:inactive-stale:1.00><lora:active-style:0.50>",
                "loras": [
                    {"name": "inactive-stale", "strength": "1.00",
                     "active": False},
                    {"name": "active-style", "strength": "0.50",
                     "active": True},
                ],
                "model": ["33", 0], "clip": ["33", 1],
            }},
            "33": {"class_type": "LazySwitchKJ", "inputs": {
                "switch": True, "on_true": ["34", 0],
                "on_false": ["35", 0],
            }},
            "34": {"class_type": "LoraLoaderModelOnly", "inputs": {
                "lora_name": "Moss\\Turbo\\active-turbo.safetensors",
                "strength_model": 1.2, "model": ["36", 0],
            }},
            "35": {"class_type": "UNETLoader", "inputs": {
                "unet_name": "Wrong\\Branch.safetensors",
            }},
            "36": {"class_type": "UNet loader with Name (Image Saver)",
                   "inputs": {"unet_name": "Moss\\Base_Model.safetensors"}},
            "29": {"class_type": "Dummy", "inputs": {}},
        }
        resources = {
            ("checkpoint", "Moss\\Base_Model.safetensors"): (
                "eaca500d93", 3456657,
            ),
            ("lora", "Moss\\Turbo\\active-turbo.safetensors"): (
                "7683fe1fb5", 3420002,
            ),
            ("lora", "active-style"): ("61f82ecc12", 3474287),
            ("lora", "inactive-stale"): ("0000000000", 1),
        }

        prompt, negative, details = civitai._build_from_prompt(
            json.dumps(graph), 1408, 1856
        )

        # Publishing must not leak private LoRA names via prompt tags,
        # "Lora hashes" or "Civitai resources".
        self.assertEqual(prompt, "a cinematic portrait")
        self.assertEqual(negative, "lowres, bad hands")
        self.assertIn("Steps: 10", details)
        self.assertIn("CFG scale: 1", details)
        self.assertIn("Seed: 638829483220291", details)
        self.assertIn("Model: Base_Model.safetensors", details)
        self.assertNotIn("Lora hashes", details)
        self.assertNotIn("Civitai resources", details)
        self.assertNotIn("Model hash", details)
        self.assertNotIn("<lora:", prompt)
        for private in ("active-turbo", "active-style", "inactive-stale"):
            self.assertNotIn(private, prompt)
            self.assertNotIn(private, details)
        self.assertNotIn("inactive-stale", details)
        self.assertNotIn("inactive-stale", prompt)
        self.assertNotIn("Wrong", details)
        self.assertNotIn("unused generated prompt", prompt)

    def test_resources_use_public_ids_and_never_leak_private_lora_names(self):
        graph = {
            "1": {"class_type": "KSampler", "inputs": {
                "seed": 7, "steps": 12, "cfg": 1.0,
                "sampler_name": "euler", "scheduler": "simple",
                "denoise": 1.0, "model": ["2", 0],
                "positive": ["3", 0], "negative": ["4", 0],
            }},
            "2": {"class_type": "LoraLoader", "inputs": {
                "lora_name": "faces\\private-face.safetensors",
                "strength_model": 0.35, "strength_clip": 0.35,
                "model": ["5", 0], "clip": ["5", 1],
            }},
            "5": {"class_type": "LoraLoader", "inputs": {
                "lora_name": "style\\public-style.safetensors",
                "strength_model": 0.5, "strength_clip": 0.5,
                "model": ["6", 0], "clip": ["6", 1],
            }},
            "6": {"class_type": "CheckpointLoaderSimple",
                  "inputs": {"ckpt_name": "Base_Model.safetensors"}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {
                "text": "a portrait <lora:public-style:0.5>", "clip": ["6", 1],
            }},
            "4": {"class_type": "CLIPTextEncode", "inputs": {
                "text": "blurry <lora:private-face:0.35>", "clip": ["6", 1],
            }},
        }
        resolved = {
            ("checkpoint", "Base_Model.safetensors"): ("eaca500d93", 3456657),
            ("lora", "style\\public-style.safetensors"): ("7683fe1fb5", 3420002),
            # Private LoRA has no Civitai sidecar.
            ("lora", "faces\\private-face.safetensors"): (None, None),
        }
        lookups = []

        def lookup(kind, name):
            lookups.append((kind, name))
            return resolved.get((kind, name), (None, None))

        prompt, negative, details = civitai._build_from_prompt(
            json.dumps(graph), 1408, 1856, resource_lookup=lookup
        )
        self.assertEqual(prompt, "a portrait")
        self.assertEqual(negative, "blurry")
        self.assertNotIn("<lora:", prompt)
        self.assertNotIn("<lora:", negative)
        self.assertNotIn("private-face", prompt + negative + details)
        self.assertNotIn("public-style", details)
        self.assertNotIn("Lora hashes", details)
        self.assertIn("Model: Base_Model.safetensors", details)
        self.assertIn("Model hash: eaca500d93", details)

        match = civitai._detail_field_value(details, "Civitai resources")
        self.assertTrue(match)
        resources = json.loads(match)
        self.assertEqual(resources[0],
                         {"type": "checkpoint", "modelVersionId": 3456657})
        self.assertEqual(resources[1],
                         {"type": "lora", "weight": 0.5,
                          "modelVersionId": 3420002})
        self.assertEqual(len(resources), 2)
        self.assertIn(("lora", "faces\\private-face.safetensors"), lookups)

    def test_lora_prompt_tags_use_graph_weights_and_safe_names(self):
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple",
                  "inputs": {"ckpt_name": "base.safetensors"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {
                "text": "a cat <lora:my-existing:0.50>", "clip": ["1", 1],
            }},
            "3": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": "blurry", "clip": ["1", 1]}},
            "4": {"class_type": "LoraLoader", "inputs": {
                "lora_name": "My Style + v2.safetensors",
                "strength_model": 0.65, "strength_clip": 0.65,
                "model": ["5", 0], "clip": ["1", 1],
            }},
            "5": {"class_type": "LoraLoader", "inputs": {
                "lora_name": "dir\\my-existing.safetensors",
                "strength_model": 0.8, "strength_clip": 0.8,
                "model": ["1", 0], "clip": ["1", 1],
            }},
            "6": {"class_type": "KSampler", "inputs": {
                "seed": 42, "steps": 20, "cfg": 7.0,
                "sampler_name": "euler", "scheduler": "normal",
                "denoise": 1.0, "model": ["4", 0],
                "positive": ["2", 0], "negative": ["3", 0],
            }},
        }
        prompt, _negative, details = civitai._build_from_prompt(
            json.dumps(graph), 512, 512
        )

        # Existing prompt tags are stripped and LoRA metadata is omitted so
        # private style mixes are not published by accident.
        self.assertEqual(prompt, "a cat")
        self.assertNotIn("<lora:", prompt)
        self.assertNotIn("my-existing", prompt)
        self.assertNotIn("my-existing", details)
        self.assertNotIn("My Style", details)
        self.assertNotIn("Lora hashes", details)
        self.assertNotIn("Civitai resources", details)
        self.assertIn("Steps: 20", details)
        self.assertIn("Model: base.safetensors", details)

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


class ResourceSidecarTests(unittest.TestCase):
    def test_metadata_sidecar_requires_matching_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.safetensors"
            path.write_bytes(b"hello")
            sidecar = Path(directory) / "model.metadata.json"
            sidecar.write_text(json.dumps({
                "size": 5,
                "sha256": "a" * 64,
                "civitai": {"id": 12345},
            }), encoding="utf-8")
            self.assertEqual(
                civitai._sidecar_model_info(str(path)),
                ("aaaaaaaaaa", 12345),
            )

            sidecar.write_text(json.dumps({
                "size": 999,
                "sha256": "a" * 64,
                "civitai": {"id": 12345},
            }), encoding="utf-8")
            # A quantized copy can have a different size from the original
            # file. Its top-level sha256 is not trusted, but the version id is
            # still valid.
            self.assertEqual(civitai._sidecar_model_info(str(path)), (None, 12345))

    def test_quantized_checkpoint_sidecar_matches_file_entry_by_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "local_quant.safetensors"
            path.write_bytes(b"x" * 100)
            sidecar = Path(directory) / "local_quant.metadata.json"
            sidecar.write_text(json.dumps({
                "size": 1000,
                "sha256": "",
                "civitai": {
                    "id": 3248918,
                    "files": [
                        {
                            "name": "original.safetensors",
                            "sizeKB": 1.0,
                            "modelVersionId": 3248918,
                            "hashes": {"SHA256": "1" * 64},
                        },
                        {
                            "name": "original.safetensors",
                            "sizeKB": 100 / 1024,
                            "modelVersionId": 3248918,
                            "hashes": {"SHA256": "2" * 64},
                        },
                    ],
                },
            }), encoding="utf-8")
            self.assertEqual(
                civitai._sidecar_model_info(str(path)),
                ("2222222222", 3248918),
            )

    def test_civitai_info_and_sha256_fallbacks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.safetensors"
            path.write_bytes(b"hello")
            info = Path(directory) / "model.civitai.info"
            info.write_text(json.dumps({
                "id": 77,
                "files": [{
                    "name": "model.safetensors",
                    "hashes": {"SHA256": "b" * 64},
                }],
            }), encoding="utf-8")
            self.assertEqual(
                civitai._sidecar_model_info(str(path)),
                ("bbbbbbbbbb", 77),
            )

            info.unlink()
            (Path(directory) / "model.sha256").write_text(
                "c" * 64 + "\n", encoding="utf-8"
            )
            self.assertEqual(
                civitai._sidecar_model_info(str(path)),
                ("cccccccccc", None),
            )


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

    def test_embedded_metadata_strips_private_lora_details(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lora.png"
            info = PngInfo()
            info.add_text(
                "parameters",
                "a portrait <lora:private-face:1.2>\n"
                "Negative prompt: blurry <lycoris:other-private:0.5>\n"
                "Steps: 20, Sampler: Euler, CFG scale: 1, Seed: 42, "
                'Lora hashes: "private-face: abcdef123456", '
                'Hashes: {"model":"1111aaaa","lora:private-face":"abcdef123456"}, '
                'Civitai resources: [{"type":"lora","weight":1.2,'
                '"modelVersionId":12345}]',
            )
            Image.new("RGB", (64, 64), (1, 2, 3)).save(path, pnginfo=info)
            data = path.read_bytes()
            result, _embedded, _notes = civitai._embed_png_metadata(
                data, data, 64, 64,
                {"embed_metadata": True, "embed_prompt": True,
                 "embed_workflow": False},
            )
            text = civitai._png_text_map(result)["parameters"]
            self.assertNotIn("<lora:", text)
            self.assertNotIn("<lycoris:", text)
            self.assertNotIn("private-face", text)
            self.assertNotIn("other-private", text)
            self.assertNotIn("Lora hashes", text)
            self.assertNotIn("Civitai resources", text)
            self.assertNotIn("lora:private-face", text)
            self.assertIn('"model": "1111aaaa"', text)
            self.assertIn("a portrait", text)
            self.assertIn("Steps: 20", text)
            self.assertIn("Seed: 42", text)

    def test_embedded_metadata_adds_public_resources_from_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "graph.png"
            info = PngInfo()
            info.add_text("parameters", "a cat\nNegative prompt: blurry\n"
                          "Steps: 20, Seed: 1, Size: 64x64")
            graph = {
                "1": {"class_type": "KSampler", "inputs": {
                    "seed": 1, "steps": 20, "cfg": 7.0,
                    "sampler_name": "euler", "scheduler": "normal",
                    "model": ["4", 0], "positive": ["2", 0],
                    "negative": ["3", 0],
                }},
                "2": {"class_type": "CLIPTextEncode", "inputs": {
                    "text": "a cat <lora:secret-face:0.8>",
                    "clip": ["4", 1],
                }},
                "3": {"class_type": "CLIPTextEncode", "inputs": {
                    "text": "blurry", "clip": ["4", 1],
                }},
                "4": {"class_type": "LoraLoader", "inputs": {
                    "lora_name": "faces\\secret-face.safetensors",
                    "strength_model": 0.8, "strength_clip": 0.8,
                    "model": ["5", 0], "clip": ["5", 1],
                }},
                "5": {"class_type": "CheckpointLoaderSimple",
                      "inputs": {"ckpt_name": "base.safetensors"}},
            }
            info.add_text("prompt", json.dumps(graph))
            Image.new("RGB", (64, 64), (12, 34, 56)).save(path, pnginfo=info)
            resolved = {
                ("checkpoint", "base.safetensors"): ("1111aaaa22", 9001),
                ("lora", "faces\\secret-face.safetensors"): ("2222bbbb33", 9002),
            }
            result, _embedded, _notes = civitai._embed_png_metadata(
                path.read_bytes(), path.read_bytes(), 64, 64,
                {"embed_metadata": True, "embed_prompt": True,
                 "embed_workflow": False},
                resource_lookup=lambda kind, name: resolved.get(
                    (kind, name), (None, None)
                ),
            )
            text = civitai._png_text_map(result)["parameters"]
            self.assertNotIn("<lora:", text)
            self.assertNotIn("secret-face", text)
            self.assertIn("Model hash: 1111aaaa22", text)
            resources = json.loads(
                civitai._detail_field_value(text, "Civitai resources")
            )
            self.assertEqual(resources, [
                {"type": "checkpoint", "modelVersionId": 9001},
                {"type": "lora", "weight": 0.8, "modelVersionId": 9002},
            ])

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
