"""Tests for 22-frame continuous long-take tail extraction and NLE auto-trim."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import stitch  # noqa: E402
import studio_db  # noqa: E402
import studio_nle  # noqa: E402


class LongTake22FramesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.out_dir = self.base / "Output"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base / "waxa_studio.db"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "WAXA_STUDIO_DB": str(self.db_path),
                "WAXA_OUTPUT_DIR": str(self.out_dir),
                "WAXA_ASSETS_DB": "",
            },
        )
        self.env_patch.start()
        with studio_db.connect():
            pass

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_link_long_take_defaults_22f_and_nle_auto_trims(self) -> None:
        proj = studio_db.create_project({"title": "LT Demo"})
        ep_id = proj["episodes"][0]["id"]
        s1 = studio_db.create_shot(proj["id"], ep_id, {"title": "Shot 1", "seconds": 5.0})
        s2 = studio_db.create_shot(proj["id"], ep_id, {"title": "Shot 2", "seconds": 5.0})

        res = studio_db.link_long_take(proj["id"], ep_id, s1["id"], s2["id"])
        self.assertEqual(res["splice_overlap_frames"], 22)

        _proj, _ep, clips = studio_nle._collect_episode_clips(proj["id"], ep_id)
        self.assertEqual(len(clips), 2)
        self.assertAlmostEqual(clips[0]["trim_in_sec"], 0.0, places=3)
        self.assertAlmostEqual(clips[1]["trim_in_sec"], 22 / 24.0, places=3)
        self.assertTrue(clips[1]["is_long_take_continuation"])
        self.assertEqual(clips[1]["splice_overlap_frames"], 22)

    def test_extract_long_take_tail_with_audio(self) -> None:
        ffmpeg = stitch._exe("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg unavailable")

        src_mp4 = self.out_dir / "shot1_demo.mp4"
        cmd = [
            ffmpeg,
            "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=3.0",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(src_mp4),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)

        proj = studio_db.create_project({"title": "LT Extract"})
        ep_id = proj["episodes"][0]["id"]
        s1 = studio_db.create_shot(proj["id"], ep_id, {"title": "S1", "asset_id": "asset_s1"})
        s2 = studio_db.create_shot(proj["id"], ep_id, {"title": "S2"})
        studio_db.link_long_take(proj["id"], ep_id, s1["id"], s2["id"])

        with mock.patch.object(
            studio_db,
            "resolve_media_map",
            return_value={"asset_s1": {"path": str(src_mp4), "kind": "video"}},
        ):
            out = studio_db.extract_long_take_tail(proj["id"], ep_id, s2["id"])

        self.assertTrue(out["ok"])
        self.assertEqual(out["overlap_frames"], 22)
        self.assertAlmostEqual(out["fps"], 24.0, delta=0.5)
        self.assertTrue(os.path.isfile(out["path"]))
        self.assertGreater(os.path.getsize(out["path"]), 1000)
        probed = stitch._probe_ffprobe(out["path"]) or {}
        self.assertTrue(probed.get("has_audio"))
        self.assertGreater(float(probed.get("duration") or 0), 0.7)
        self.assertLess(float(probed.get("duration") or 0), 1.3)


if __name__ == "__main__":
    unittest.main()
