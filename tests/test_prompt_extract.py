"""Offline tests for generation-metadata prompt extraction.

Covers the system-prompt leak fix: enhancer / anti-prompt nodes splice their
system role instruction into the saved prompt, and the reader must surface the
user side. These tests build synthetic API-prompt graphs and call the extractor
directly, so no ComfyUI runtime or database is needed.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[1]
os.environ.setdefault("WAXA_DISABLE_ROUTES", "1")

spec = importlib.util.spec_from_file_location(
    "waxa_test_pkg.assets_query_read", PACK_DIR / "assets_query_read.py"
)
aq = importlib.util.module_from_spec(spec)
sys.modules["waxa_test_pkg.assets_query_read"] = aq
spec.loader.exec_module(aq)


def _meta() -> dict:
    return {"prompt": None, "negative_prompt": None, "resources": [], "params": {}}


class SamplerChainTests(unittest.TestCase):
    def test_role_split_and_orphan_excluded(self):
        graph = {
            "1": {"class_type": "ClownsharKSampler_Beta", "inputs": {
                "positive": ["2", 0], "negative": ["3", 0]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": ["4", 0]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "bad anatomy"}},
            "4": {"class_type": "StringFormat", "inputs": {
                "f_string": "{a}\n\nThe user's words: {b}",
                "values.a": ["5", 0], "values.b": ["6", 0]}},
            "5": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "SYSTEM: You are an expert prompt engineer."}},
            "6": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "a girl on a horse at sunset"}},
            "7": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "ORPHAN SYSTEM PANEL never wired to the sampler"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "a girl on a horse at sunset")
        self.assertEqual(meta["negative_prompt"], "bad anatomy")

    def test_guider_follow(self):
        graph = {
            "1": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["8", 0], "guider": ["2", 0], "latent_image": ["9", 0]}},
            "2": {"class_type": "CFGGuider", "inputs": {
                "positive": ["3", 0], "negative": ["4", 0]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {
                "text": "opulent bride in a courtyard"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {
                "text": "deformed hands"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "opulent bride in a courtyard")
        self.assertEqual(meta["negative_prompt"], "deformed hands")

    def test_shared_encoder_negative_not_reused(self):
        graph = {
            "1": {"class_type": "KSampler", "inputs": {
                "positive": ["2", 0], "negative": ["2", 0]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "positive scene only"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "positive scene only")
        self.assertIsNone(meta["negative_prompt"])

    def test_switch_picks_enabled_branch(self):
        graph = {
            "1": {"class_type": "KSampler", "inputs": {
                "positive": ["2", 0], "negative": ["3", 0]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": ["4", 0]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "bad"}},
            "4": {"class_type": "FastSwitch", "inputs": {
                "switch": True, "on_true": ["5", 0], "on_false": ["6", 0]}},
            "5": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "enabled user phrase"}},
            "6": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "bypassed system phrase"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "enabled user phrase")


    def test_flux_wildcard_chain(self):
        graph = {
            "1": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["8", 0], "guider": ["2", 0], "latent_image": ["9", 0]}},
            "2": {"class_type": "BasicGuider", "inputs": {
                "model": ["151", 0], "conditioning": ["55", 0]}},
            "55": {"class_type": "CLIPTextEncodeFlux", "inputs": {
                "clip_l": "", "t5xxl": ["106", 0], "guidance": 4.0}},
            "106": {"class_type": "ImpactWildcardProcessor", "inputs": {
                "wildcard_text": "masterpiece, film grain", "populated_text": "masterpiece, film grain"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "masterpiece, film grain")

    def test_any_switch_branch(self):
        graph = {
            "1": {"class_type": "KSampler", "inputs": {
                "positive": ["2", 0], "negative": ["3", 0]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": ["4", 0]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "bad"}},
            "4": {"class_type": "Any Switch (rgthree)", "inputs": {
                "any_02": ["5", 0]}},
            "5": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "selected branch phrase"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "selected branch phrase")

    def test_video_h3_fl2v_keeps_prompt_and_picker(self):
        # SamplerCustomAdvanced -> BasicGuider -> image-to-video node -> prompt.
        # KSamplerSelect only picks a sampler name; it must not be mistaken for
        # the sampler (that would empty the closure and drop the real prompt).
        graph = {
            "1": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["8", 0], "guider": ["2", 0], "sampler": ["3", 0],
                "sigmas": ["9", 0], "latent_image": ["4", 0]}},
            "2": {"class_type": "BasicGuider", "inputs": {
                "model": ["10", 0], "conditioning": ["4", 0]}},
            "3": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "er_sde"}},
            "4": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {
                "prompt": ["5", 0], "clip": ["11", 0], "vae": ["12", 0]}},
            "5": {"class_type": "PrimitiveStringMultiline", "inputs": {
                "value": "wide snow valley, a tiny red umbrella in the far lower left"}},
        }
        meta = _meta()
        aq._extract_comfy(graph, meta)
        self.assertEqual(meta["prompt"], "wide snow valley, a tiny red umbrella in the far lower left")
        self.assertEqual(meta["params"].get("sampler_name"), "er_sde")


class ReasoningStripTests(unittest.TestCase):
    def test_closed_think_stripped(self):
        self.assertEqual(
            aq._strip_reasoning("<think>hidden reasoning</think>real prompt"),
            "real prompt",
        )

    def test_open_think_kept(self):
        self.assertEqual(
            aq._strip_reasoning("<think>unfinished reasoning"),
            "<think>unfinished reasoning",
        )

    def test_empty_returns_none(self):
        self.assertIsNone(aq._strip_reasoning(""))


if __name__ == "__main__":
    unittest.main()
