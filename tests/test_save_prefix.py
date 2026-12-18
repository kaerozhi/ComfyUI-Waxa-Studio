"""Offline tests for the save-node ``filename_prefix`` normalization rules.

Loads ``nodes/_prefix.py`` directly so the heavy ComfyUI imports pulled in by
``nodes/save_project_media.py`` are not required.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[1] / "nodes" / "_prefix.py"
_spec = importlib.util.spec_from_file_location("waxa_prefix", _MODULE_PATH)
_prefix = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_prefix)


class SanitizeSavePrefixTests(unittest.TestCase):
    def test_plain_prefix_unchanged(self):
        self.assertEqual(_prefix.sanitize_save_prefix("ComfyUI"), "ComfyUI")

    def test_subfolder_plain(self):
        self.assertEqual(_prefix.sanitize_save_prefix("Moss/Moss"), "Moss/Moss")

    def test_backslash_normalized_to_slash(self):
        self.assertEqual(_prefix.sanitize_save_prefix("Moss\\Moss"), "Moss/Moss")

    def test_browser_token_segment_preserved(self):
        raw = "Moss/%date:yyyy-MM-dd%/Moss"
        self.assertEqual(_prefix.sanitize_save_prefix(raw), raw)

    def test_node_widget_token_preserved(self):
        raw = "shots/%KSampler.seed%/image"
        self.assertEqual(_prefix.sanitize_save_prefix(raw), raw)

    def test_server_token_preserved(self):
        raw = "Moss/%year%-%month%-%day%/Moss"
        self.assertEqual(_prefix.sanitize_save_prefix(raw), raw)

    def test_literal_illegal_chars_replaced(self):
        self.assertEqual(
            _prefix.sanitize_save_prefix("a:b?c*d|e\"f<g>h"),
            "a_b_c_d_e_f_g_h",
        )

    def test_mixed_segments(self):
        raw = "Moss/a:b/%date:yyyy-MM-dd%/Moss"
        self.assertEqual(
            _prefix.sanitize_save_prefix(raw),
            "Moss/a_b/%date:yyyy-MM-dd%/Moss",
        )

    def test_empty_prefix_falls_back_to_default(self):
        self.assertEqual(_prefix.sanitize_save_prefix(""), "ComfyUI")
        self.assertEqual(_prefix.sanitize_save_prefix("   "), "ComfyUI")
        self.assertEqual(_prefix.sanitize_save_prefix(None), "ComfyUI")

    def test_repeated_separators_collapsed(self):
        self.assertEqual(_prefix.sanitize_save_prefix("Moss//Moss\\"), "Moss/Moss")


class UnresolvedPrefixErrorTests(unittest.TestCase):
    def test_clean_prefix_returns_none(self):
        self.assertIsNone(_prefix.unresolved_prefix_error("Moss/%year%/%month%/Moss"))
        self.assertIsNone(_prefix.unresolved_prefix_error("ComfyUI"))

    def test_unresolved_browser_token_reports_message(self):
        problem = _prefix.unresolved_prefix_error("Moss/%date:yyyy-MM-dd%/Moss")
        self.assertIsNotNone(problem)
        self.assertIn("%date:yyyy-MM-dd%", problem)

    def test_sanitized_literal_has_no_error(self):
        cleaned = _prefix.sanitize_save_prefix("a:b?c")
        self.assertIsNone(_prefix.unresolved_prefix_error(cleaned))


if __name__ == "__main__":
    unittest.main()
