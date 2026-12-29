"""Unit tests for CIELAB color indexing/search, content rating batch, and auto-tagger."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import waxa_asset_batch  # noqa: E402
import waxa_auto_tagger  # noqa: E402
import waxa_colors  # noqa: E402


class ColorsAndAutoTaggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.idx_db = self.base / "waxa_asset_flags.db"
        self.comfy_db = self.base / "comfyui.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_color_extract_index_and_match(self) -> None:
        red_img = self.base / "red.png"
        blue_img = self.base / "blue.png"
        bw_img = self.base / "bw.png"
        Image.new("RGB", (64, 64), (200, 45, 40)).save(red_img)
        Image.new("RGB", (64, 64), (48, 73, 92)).save(blue_img)  # #30495C
        Image.new("RGB", (64, 64), (120, 120, 120)).save(bw_img)

        stats = waxa_colors.build_color_index(
            str(self.idx_db),
            [
                ("c_red", str(red_img), 100),
                ("c_blue", str(blue_img), 100),
                ("c_bw", str(bw_img), 100),
            ],
            workers=2,
        )
        self.assertEqual(stats["indexed"], 3)

        # Match #30495C at high accuracy (85) -> only c_blue
        matched_blue = waxa_colors.matching_content_ids(str(self.idx_db), "#30495C", 85)
        self.assertEqual(matched_blue, ["c_blue"])

        # Match red -> only c_red
        matched_red = waxa_colors.matching_content_ids(str(self.idx_db), "#C82D28", 80)
        self.assertEqual(matched_red, ["c_red"])

        # Match achromatic -> only c_bw
        matched_bw = waxa_colors.matching_content_ids(str(self.idx_db), "achromatic", 75)
        self.assertEqual(matched_bw, ["c_bw"])

    def test_auto_tagger_dimensions_and_content_rating(self) -> None:
        # 1. Ancient Chinese wuxia storyboard shot (PG)
        r1 = waxa_auto_tagger.classify_asset(
            path="D:/AI/Output/Projects/鸣蛙梦夏短篇集/EP09_泼墨游侠/Act01_Scn06_Clip010_超广角侠客召唤青龙_v2.png",
            prompt="ink wash chinese painting, cinematic lighting, extreme wide shot, wuxia swordsman summoning a cyan dragon under moonlight, misty mountains, night",
        )
        self.assertEqual(r1["category"], "storyboard_ref")
        self.assertEqual(r1["content_rating"], "pg")
        for expected in ("人物", "男人", "动物", "龙", "自然", "山水", "传统绘画", "水墨", "大远景", "武侠", "夜景", "电影光"):
            self.assertIn(expected, r1["tags"])

        # 2. Character LoRA + R-rated lingerie portrait
        r2 = waxa_auto_tagger.classify_asset(
            path="D:/AI/Output/Moss/2026-12-25/img_001.png",
            prompt="1girl, lace lingerie, seductive gaze, upper body, warm lighting, photorealistic, dslr",
            resources=[{"type": "lora", "name": "moss/Characters/tifa_lockhart_v2.safetensors", "weight": 0.8}],
        )
        self.assertEqual(r2["category"], "character")
        self.assertEqual(r2["content_rating"], "r")
        self.assertIn("蒂法", r2["tags"])
        self.assertIn("写实", r2["tags"])
        self.assertIn("半身", r2["tags"])

        # 3. X-rated nude & XXX-rated explicit
        r3 = waxa_auto_tagger.classify_asset(prompt="1girl, completely nude, exposed breasts, studio lighting")
        self.assertEqual(r3["content_rating"], "x")
        r4 = waxa_auto_tagger.classify_asset(prompt="1boy 1girl, having sex, vaginal penetration")
        self.assertEqual(r4["content_rating"], "xxx")

        # 4. Empty prompt -> never guesses content_rating!
        r5 = waxa_auto_tagger.classify_asset(path="D:/AI/Output/unknown_001.png", prompt="")
        self.assertEqual(r5["content_rating"], "")
        self.assertEqual(r5["tags"], [])

    def test_batch_content_rating(self) -> None:
        con = sqlite3.connect(str(self.comfy_db))
        try:
            con.executescript(
                """
                CREATE TABLE assets (
                    id VARCHAR(36) PRIMARY KEY,
                    content_id VARCHAR(36) NOT NULL,
                    name VARCHAR(512) NOT NULL,
                    user_metadata JSON,
                    updated_at DATETIME NOT NULL
                );
                INSERT INTO assets VALUES ('a1', 'c1', 'x.png', '{}', '2026-12-29 00:00:00');
                """
            )
            con.commit()
        finally:
            con.close()

        res = waxa_asset_batch.batch_content_rating(str(self.comfy_db), ["a1"], "r")
        self.assertTrue(res["ok"])
        self.assertEqual(res["content_rating"], "r")

        bad = waxa_asset_batch.batch_content_rating(str(self.comfy_db), ["a1"], "invalid")
        self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()
