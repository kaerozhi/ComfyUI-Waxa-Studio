"""Offline tests for the output organizer.

Run with the ComfyUI venv (aiohttp + Pillow are available there):

    & "D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe" -X utf8 test_organize.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from PIL import Image


PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

# Load the package with a synthetic name so organize's relative import
# (``from .assets_query import ...``) resolves without installing anything.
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


assets_query = _load("assets_query", "assets_query.py")
organize = _load("organize", "organize.py")


class SequenceSpecTests(unittest.TestCase):
    def test_widths(self):
        self.assertEqual(organize._sequence_spec("<000x>"), ("<000x>", 4))
        self.assertEqual(organize._sequence_spec("<000>"), ("<000>", 3))
        self.assertEqual(organize._sequence_spec("<x>"), ("<x>", 1))
        self.assertEqual(organize._sequence_spec("no-sequence"), ("", 0))


class CleanSegmentTests(unittest.TestCase):
    def test_trims_edge_separators(self):
        self.assertEqual(organize._clean_segment("  title- "), "title")
        self.assertEqual(organize._clean_segment("...name..."), "name")
        self.assertEqual(organize._clean_segment("a--b"), "a-b")
        self.assertEqual(organize._clean_segment("  a   b  "), "a b")


class RenderTests(unittest.TestCase):
    def test_empty_optional_title_leaves_no_trailing_dash(self):
        rendered, width = organize._render(
            "<date>/<title:optional>",
            {},
            datetime(2026, 12, 10, 12, 0, 0),
        )
        self.assertEqual(rendered, "2026-12-10")
        self.assertEqual(width, 0)

    def test_empty_optional_between_tokens_collapses(self):
        rendered, _ = organize._render(
            "<date>/<title:optional>-<seed>",
            {"params": {"seed": 42}},
            datetime(2026, 12, 10, 12, 0, 0),
        )
        self.assertEqual(rendered, "2026-12-10/42")

    def test_bare_x_sequence_is_one_digit(self):
        rendered, width = organize._render(
            "model-<x>",
            {"params": {"seed": 1}},
            datetime(2026, 12, 10),
        )
        self.assertEqual(width, 1)
        self.assertIn("__WAXA_SEQ__", rendered)


class IdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="waxa-org-test-")
        self.out = os.path.join(self.tmp, "output")
        os.makedirs(self.out)
        self._orig_output_dir = organize._output_dir
        self._orig_read_meta = organize._read_file_meta
        organize._output_dir = lambda: self.out
        # These tests focus on naming/idempotency, not PNG metadata parsing.
        organize._read_file_meta = lambda _path: {}

    def tearDown(self):
        organize._output_dir = self._orig_output_dir
        organize._read_file_meta = self._orig_read_meta
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _png(self, relative_name: str) -> str:
        path = os.path.join(self.out, relative_name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Image.new("RGB", (4, 4)).save(path)
        return path

    def test_plain_name_is_already_organized(self):
        path = self._png("model.png")
        cfg = {"template": "model", "protected": [], "min_age_minutes": 0}
        result = organize._organize_file(path, cfg, dry_run=False)
        self.assertEqual(result["reason"], "already_organized")
        self.assertTrue(os.path.exists(path))

    def test_collision_suffix_is_not_incremented_on_second_scan(self):
        # First scan: model.png is taken, so the file is stored as model-2.png.
        # A second scan must recognise the "-2" collision suffix instead of
        # renaming it to model-3.
        self._png("model.png")
        collision = self._png("model-2.png")
        cfg = {"template": "model", "protected": [], "min_age_minutes": 0}

        first = organize._organize_file(collision, cfg, dry_run=False)
        self.assertEqual(first["reason"], "already_organized")
        self.assertTrue(os.path.exists(collision))
        self.assertFalse(os.path.exists(os.path.join(self.out, "model-3.png")))

    def test_numbered_sequence_is_idempotent(self):
        path = self._png("model-001.png")
        cfg = {"template": "model-<000x>", "protected": [], "min_age_minutes": 0}
        result = organize._organize_file(path, cfg, dry_run=False)
        self.assertEqual(result["reason"], "already_organized")

    def test_file_in_wrong_folder_is_moved(self):
        # A file sitting in a stale folder must move into the date folder
        # derived from its mtime, even when the filename itself is unchanged.
        path = self._png("old-folder/model.png")
        now = time.time()
        os.utime(path, (now, now))
        target_date = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        cfg = {
            "template": "<date:yyyy-MM-dd>/model",
            "protected": [],
            "min_age_minutes": 0,
        }
        result = organize._organize_file(path, cfg, dry_run=False)
        self.assertTrue(result["moved"], result)
        self.assertTrue(
            os.path.exists(os.path.join(self.out, target_date, "model.png"))
        )

    def test_retarget_failure_restores_the_file_and_journals_rollback(self):
        path = self._png("old-folder/model.png")
        log_path = os.path.join(self.tmp, "waxa_operations.jsonl")
        cfg = {
            "template": "organized/model",
            "protected": [],
            "min_age_minutes": 0,
        }
        with mock.patch.dict(
            os.environ,
            {
                "WAXA_STUDIO_DB": os.path.join(self.tmp, "studio.db"),
                "WAXA_OPERATION_LOG": log_path,
            },
        ), mock.patch.object(
            organize,
            "_retarget_content",
            side_effect=OSError("asset database is locked"),
        ):
            with self.assertRaisesRegex(OSError, "organize retarget failed"):
                organize._organize_file(path, cfg, dry_run=False)

        target = os.path.join(self.out, "organized", "model.png")
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(target))
        events = [
            json.loads(line)
            for line in Path(log_path).read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(
            [event["phase"] for event in events],
            ["planned", "rolled_back"],
        )
        self.assertEqual(events[-1]["operation_id"], events[0]["operation_id"])
        self.assertIn("asset database is locked", events[-1]["error"])


class OutputPathResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="waxa-path-test-")
        self.out = os.path.join(self.tmp, "output")
        os.makedirs(self.out)
        self._orig = organize._output_dir
        organize._output_dir = lambda: self.out

    def tearDown(self):
        organize._output_dir = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_normal_subfolder(self):
        resolved = organize._resolve_output_file("sub", "a.png")
        self.assertEqual(
            resolved, os.path.abspath(os.path.join(self.out, "sub", "a.png"))
        )

    def test_traversal_is_rejected(self):
        self.assertIsNone(organize._resolve_output_file("", "../evil.png"))
        self.assertIsNone(
            organize._resolve_output_file("sub", "../../evil.png")
        )

    def test_absolute_and_empty_filename_rejected(self):
        self.assertIsNone(organize._resolve_output_file("", ""))
        self.assertIsNone(
            organize._resolve_output_file("", os.path.join(self.out, "a.png"))
        )

    def test_absolute_subfolder_escaping_root_rejected(self):
        outside = os.path.join(self.tmp, "elsewhere")
        os.makedirs(outside)
        self.assertIsNone(
            organize._resolve_output_file(outside, "a.png")
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
