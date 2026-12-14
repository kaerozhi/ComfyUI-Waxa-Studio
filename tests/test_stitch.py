"""Offline tests for video stitching and FCP7 XML export."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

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


stitch = _load("stitch", "stitch.py")


class PlanTests(unittest.TestCase):
    def test_follows_first_clip_and_caps_height(self):
        clips = [
            {"info": {"width": 1920, "height": 1080, "fps": 24.0}},
            {"info": {"width": 1280, "height": 720, "fps": 30.0}},
        ]
        w, h, fps = stitch._plan(clips, height_cap=720, fps_choice=None)
        self.assertEqual((w, h), (1280, 720))
        self.assertEqual(fps, 30.0)

    def test_locks_fps_when_requested(self):
        clips = [{"info": {"width": 1280, "height": 720, "fps": 60.0}}]
        _, _, fps = stitch._plan(clips, height_cap=0, fps_choice=24)
        self.assertEqual(fps, 24.0)


class NormaliseAndCommandTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.vid1 = os.path.join(self.dir, "a.mp4")
        self.vid2 = os.path.join(self.dir, "b.mp4")
        for p in (self.vid1, self.vid2):
            with open(p, "wb") as f:
                f.write(b"fake")

    def test_normalise_clamps_short_range_instead_of_resetting(self):
        rows = {"1": {"path": self.vid1, "title": "A"}}
        with mock.patch.object(
            stitch,
            "_probe",
            return_value={"width": 1280, "height": 720, "fps": 24.0, "duration": 10.0, "has_audio": True},
        ):
            clips = stitch._normalise([{"id": "1", "in": 5.0, "out": 5.01}], rows)
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["in"], 5.0)
        self.assertAlmostEqual(clips[0]["out"], 5.2, places=3)

    def test_normalise_rejects_non_numeric_bounds(self):
        rows = {"1": {"path": self.vid1, "title": "A"}}
        with mock.patch.object(
            stitch,
            "_probe",
            return_value={"width": 1280, "height": 720, "fps": 24.0, "duration": 10.0, "has_audio": True},
        ):
            with self.assertRaises(ValueError):
                stitch._normalise([{"id": "1", "in": "bad", "out": 5.0}], rows)

    def test_build_command_pads_audio_and_adds_silence_for_muted_clip(self):
        clips = [
            {
                "id": "1",
                "path": self.vid1,
                "name": "A",
                "info": {"has_audio": True},
                "in": 0.0,
                "out": 3.0,
                "duration": 3.0,
            },
            {
                "id": "2",
                "path": self.vid2,
                "name": "B",
                "info": {"has_audio": False},
                "in": 1.0,
                "out": 4.0,
                "duration": 3.0,
            },
        ]
        cmd = stitch._build_command(
            "ffmpeg", clips, 1280, 720, 24.0, "contain", True, "out.mp4"
        )
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("anullsrc=r=48000:cl=stereo", cmd)
        self.assertIn("apad,atrim=duration=3.000,asetpts=PTS-STARTPTS[a0]", fc)
        self.assertIn("apad,atrim=duration=3.000,asetpts=PTS-STARTPTS[a1]", fc)
        self.assertIn("concat=n=2:v=1:a=1[vout][aout]", fc)

    def test_xmeml_escapes_special_characters(self):
        clips = [
            {
                "id": "1",
                "path": self.vid1,
                "name": 'Clip <1> & "test"',
                "info": {"width": 1280, "height": 720, "fps": 24.0, "duration": 5.0, "has_audio": True},
                "in": 0.0,
                "out": 3.0,
                "duration": 3.0,
            }
        ]
        xml = stitch._xmeml(clips, 1280, 720, 24.0, True, 'Seq & <Main>')
        self.assertIn("Seq &amp; &lt;Main&gt;", xml)
        self.assertIn("Clip &lt;1&gt; &amp;", xml)

    def test_image_clips_normalise_and_build_animatic_command(self):
        import tempfile
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            img_path = os.path.join(tmp, "board.png")
            Image.new("RGB", (1280, 720), (40, 80, 120)).save(img_path)

            rows = {"img1": {"name": "board.png", "path": img_path, "title": "分镜图1"}}
            clips = stitch._normalise([{"id": "img1", "duration": 3.0}], rows)
            self.assertEqual(len(clips), 1)
            self.assertTrue(clips[0]["is_image"])
            self.assertEqual(clips[0]["duration"], 3.0)
            self.assertEqual(clips[0]["info"]["width"], 1280)

            cmd = stitch._build_command(
                "ffmpeg",
                clips,
                1280,
                720,
                24.0,
                "contain",
                True,
                os.path.join(tmp, "animatic.mp4"),
            )
            self.assertIn("-loop", cmd)
            self.assertIn("anullsrc=r=48000:cl=stereo", cmd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
