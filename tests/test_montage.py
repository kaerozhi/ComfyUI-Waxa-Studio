"""Offline tests for the montage composer.

Run with the ComfyUI venv (Pillow is available there):

    & "D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe" -X utf8 test_montage.py
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

from PIL import Image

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


montage = _load("montage", "montage.py")


class LayoutTests(unittest.TestCase):
    def test_three_portraits_one_big_two_small(self):
        # The complaint that started this: three same-shape frames used to land
        # in a 2x2 grid with one empty corner.
        self.assertEqual(
            montage._plan([0.76, 0.76, 0.76], "auto", 0, 0, 2000, 0), (1, 2)
        )

    def test_pairs_always_sit_side_by_side(self):
        self.assertEqual(montage._plan([0.76, 0.76], "auto", 0, 0, 2000, 0), (2,))

    def test_wide_frame_earns_its_own_row(self):
        shape = montage._plan([1.5, 0.66, 0.75], "auto", 0, 0, 2000, 0)
        self.assertEqual(shape[0], 1)

    def test_pinned_rows_respected(self):
        shape = montage._plan([0.76] * 4, "rows", 2, 0, 2000, 0)
        self.assertEqual(len(shape), 2)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _items(self, specs):
        items = []
        for index, (width, height) in enumerate(specs):
            path = os.path.join(self.dir, f"{index}.png")
            Image.new("RGB", (width, height), (200, 80, 80)).save(path)
            items.append({"path": path, "title": f"T{index}"})
        return items

    def test_every_row_is_full_width_and_bottom_is_flush(self):
        sheet, notes = montage.build_montage(
            self._items([(380, 500)] * 3), gap=0, background="#ffffff"
        )
        self.assertEqual(notes, [])
        # Nothing was left empty: the last row of a 1+2 sheet reaches the edge.
        self.assertEqual(sheet.getpixel((sheet.width - 2, sheet.height - 2)), (200, 80, 80))

    def test_long_edge_is_honoured(self):
        sheet, _ = montage.build_montage(
            self._items([(380, 500)] * 3), gap=0, long_edge=1600
        )
        self.assertLessEqual(abs(max(sheet.size) - 1600), 2)

    def test_border_pads_the_finished_sheet(self):
        plain, _ = montage.build_montage(self._items([(380, 500)] * 3), gap=10)
        padded, _ = montage.build_montage(
            self._items([(380, 500)] * 3), gap=10, border=40
        )
        self.assertEqual(padded.width - plain.width, 80)
        self.assertEqual(padded.height - plain.height, 80)
        self.assertEqual(padded.getpixel((4, 4)), (255, 255, 255))

    def test_border_scales_nothing_inside(self):
        # The border is applied after the size step, so the picture itself keeps
        # the size it would have had on its own.
        plain, _ = montage.build_montage(
            self._items([(380, 500)] * 2), gap=0, long_edge=1200
        )
        padded, _ = montage.build_montage(
            self._items([(380, 500)] * 2), gap=0, long_edge=1200, border=32
        )
        self.assertEqual(padded.width - plain.width, 64)

    def test_canvas_budget_wins_over_the_request(self):
        sheet, notes = montage.build_montage(
            self._items([(380, 500)] * 9), gap=0, long_edge=9999
        )
        self.assertLessEqual(sheet.height, montage.MAX_HEIGHT)
        self.assertTrue(notes)

    def test_two_frames_read_as_one_band(self):
        sheet, _ = montage.build_montage(self._items([(380, 500)] * 2), gap=0)
        self.assertAlmostEqual(sheet.width / sheet.height, 1.52, delta=0.05)


if __name__ == "__main__":
    unittest.main(verbosity=2)
