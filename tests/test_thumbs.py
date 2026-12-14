"""Thumbnail route: cache keys, clamps, decoding, and the handler's replies.

Run with the ComfyUI venv:

    & "D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe" -X utf8 test_thumbs.py
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[1]
COMFY_ROOT = PACK_DIR.parents[1]
sys.path.insert(0, str(COMFY_ROOT))
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_thumb_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_thumb_pkg"] = pkg

spec = importlib.util.spec_from_file_location("waxa_thumb_pkg.thumbs", PACK_DIR / "thumbs.py")
thumbs = importlib.util.module_from_spec(spec)
sys.modules["waxa_thumb_pkg.thumbs"] = thumbs
spec.loader.exec_module(thumbs)

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import make_mocked_request  # noqa: E402


class ClampTests(unittest.TestCase):
    def test_width_defaults_and_bounds(self):
        self.assertEqual(thumbs.clamp_width(None), thumbs.DEFAULT_WIDTH)
        self.assertEqual(thumbs.clamp_width("abc"), thumbs.DEFAULT_WIDTH)
        self.assertEqual(thumbs.clamp_width(10), thumbs.MIN_WIDTH)
        self.assertEqual(thumbs.clamp_width(9999), thumbs.MAX_WIDTH)
        self.assertEqual(thumbs.clamp_width("480"), 480)

    def test_at_never_negative_or_nan(self):
        self.assertEqual(thumbs.clamp_at(-4), 0.0)
        self.assertEqual(thumbs.clamp_at("nan"), 0.0)
        self.assertEqual(thumbs.clamp_at(None), 0.0)
        self.assertEqual(thumbs.clamp_at("1.25"), 1.25)


class CacheKeyTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="waxa-thumb-")
        self.file = os.path.join(self.dir, "clip.mp4")
        with open(self.file, "wb") as handle:
            handle.write(b"0" * 32)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_same_inputs_same_key(self):
        first = thumbs.cache_key(self.file, 1.0, 320)
        second = thumbs.cache_key(self.file, 1.0, 320)
        self.assertEqual(first, second)

    def test_time_and_width_matter(self):
        base = thumbs.cache_key(self.file, 1.0, 320)
        self.assertNotEqual(base, thumbs.cache_key(self.file, 2.0, 320))
        self.assertNotEqual(base, thumbs.cache_key(self.file, 1.0, 480))

    def test_a_rewritten_file_gets_a_new_key(self):
        base = thumbs.cache_key(self.file, 1.0, 320)
        os.utime(self.file, (1_700_000_000, 1_700_000_000))
        with open(self.file, "wb") as handle:
            handle.write(b"1" * 64)
        self.assertNotEqual(base, thumbs.cache_key(self.file, 1.0, 320))

    def test_missing_file_still_returns_a_key(self):
        self.assertTrue(thumbs.cache_key(os.path.join(self.dir, "nope.mp4"), 0, 320))


def _ffmpeg_available() -> str | None:
    return os.environ.get("WAXA_FFMPEG") or shutil.which("ffmpeg")


@unittest.skipUnless(_ffmpeg_available(), "needs ffmpeg to make a test clip")
class DecodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="waxa-thumb-decode-")
        cls.clip = os.path.join(cls.dir, "clip.mp4")
        subprocess.run(
            [
                _ffmpeg_available(),
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=320x180:rate=24:duration=3",
                "-pix_fmt",
                "yuv420p",
                cls.clip,
            ],
            check=True,
        )
        cls.thumbs_dir = os.path.join(cls.dir, "cache")
        os.environ["WAXA_THUMB_DIR"] = cls.thumbs_dir

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)
        os.environ.pop("WAXA_THUMB_DIR", None)

    def test_make_thumb_writes_a_cached_jpeg(self):
        target = thumbs.make_thumb(self.clip, 1.0, 320)
        self.assertTrue(target and os.path.isfile(target))
        self.assertTrue(target.endswith(".jpg"))
        self.assertLessEqual(os.path.getsize(target), 200_000)
        # second call must not decode again: same path, already there
        self.assertEqual(target, thumbs.make_thumb(self.clip, 1.0, 320))

    def test_prune_keeps_the_cache_under_the_limit(self):
        self.assertIsNotNone(thumbs.make_thumb(self.clip, 0.5, 160))
        thumbs.CACHE_LIMIT = 0
        try:
            removed = thumbs.prune_cache(force=True)
        finally:
            thumbs.CACHE_LIMIT = 6000
        self.assertGreaterEqual(removed, 1)


class HandlerTests(unittest.TestCase):
    def run_handler(self, query):
        suffix = "&".join(f"{key}={value}" for key, value in query.items())
        path = "/waxa/media/thumb" + (f"?{suffix}" if suffix else "")
        request = make_mocked_request("GET", path)
        return asyncio.run(thumbs.media_thumb(request))

    def test_missing_id_is_a_400(self):
        response = self.run_handler({})
        self.assertEqual(response.status, 400)

    def test_unknown_id_is_a_404(self):
        response = self.run_handler({"id": "no-such-asset"})
        self.assertEqual(response.status, 404)

    def test_route_registers_under_the_api_mount(self):
        # The page fetches /api/waxa/media/thumb, so the route itself is bare.
        source = (PACK_DIR / "thumbs.py").read_text(encoding="utf-8")
        self.assertIn('"/waxa/media/thumb"', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
