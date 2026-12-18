"""Offline tests for standalone (no ComfyUI core) path resolution.

Covers the "no WAXA_* env + folder_paths unavailable" boot path that the
regular suites skip by setting WAXA_USER_DIR / WAXA_OUTPUT_DIR explicitly.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[1]
os.environ["WAXA_DISABLE_ROUTES"] = "1"

pkg = types.ModuleType("waxa_standalone_paths_pkg")
pkg.__path__ = [str(PACK_DIR)]
sys.modules["waxa_standalone_paths_pkg"] = pkg


def _load(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(
        f"waxa_standalone_paths_pkg.{module_name}", PACK_DIR / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"waxa_standalone_paths_pkg.{module_name}"] = module
    spec.loader.exec_module(module)
    return module


waxa_common = _load("waxa_common", "waxa_common.py")
studio_db = _load("studio_db", "studio_db.py")
publish_targets = _load("publish_targets", "publish_targets.py")
organize = _load("organize", "organize.py")
thumbs = _load("thumbs", "thumbs.py")
civitai_publish = _load("civitai_publish", "civitai_publish.py")
assets_query = _load("assets_query", "assets_query.py")
standalone = _load("standalone", "standalone.py")

_ENV_KEYS = (
    "WAXA_STUDIO_DB",
    "WAXA_OUTPUT_DIR",
    "WAXA_USER_DIR",
    "WAXA_ASSETS_DB",
    "WAXA_INPUT_DIR",
    "WAXA_TEMP_DIR",
    "WAXA_THUMB_DIR",
    "WAXA_AUTH_STATE",
    "WAXA_PAIR_BASE_URL",
)


class StandalonePathResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        for key in _ENV_KEYS:
            os.environ.pop(key, None)
        self._saved_fp = sys.modules.pop("folder_paths", None)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if self._saved_fp is not None:
            sys.modules["folder_paths"] = self._saved_fp
        else:
            sys.modules.pop("folder_paths", None)
        studio_db._INITIALIZED_PATH = None

    def test_defaults_resolve_without_env_or_folder_paths(self) -> None:
        # All resolvers must degrade to standalone defaults instead of raising
        # ModuleNotFoundError / AttributeError when ComfyUI core is absent.
        self.assertTrue(os.path.isdir(waxa_common.user_dir()))
        self.assertTrue(os.path.isdir(waxa_common.output_dir()))
        self.assertTrue(os.path.isdir(waxa_common.input_dir()))
        self.assertTrue(waxa_common.temp_dir())

        db_path = studio_db.db_path()
        self.assertIn(os.path.join("default", "comfyui-waxa-tools"), db_path)

        self.assertTrue(publish_targets._settings_dir())
        self.assertTrue(organize._user_dir())
        self.assertTrue(organize._output_dir())
        self.assertTrue(thumbs.thumbs_dir())
        self.assertTrue(civitai_publish._settings_dir())

        # No asset database discoverable standalone -> empty path, callers guard it.
        self.assertEqual(assets_query._assets_db_path(), "")
        roots = assets_query._root_prefixes()
        self.assertEqual(set(roots), {"output", "input", "temp"})

    def test_studio_db_follows_waxa_user_dir(self) -> None:
        user_dir = os.path.join(self._tmp.name, "user")
        os.makedirs(user_dir, exist_ok=True)
        os.environ["WAXA_USER_DIR"] = user_dir
        self.assertEqual(
            studio_db.db_path(),
            os.path.join(user_dir, "default", "comfyui-waxa-tools", "waxa_studio.db"),
        )

    def _detect(self, plugin_dir: Path) -> str | None:
        orig = standalone._running_comfy_user_dir
        standalone._running_comfy_user_dir = lambda: None
        try:
            return standalone._detect_user_dir(plugin_dir)
        finally:
            standalone._running_comfy_user_dir = orig

    def test_detect_user_dir_picks_marked_sibling(self) -> None:
        plugin = Path(self._tmp.name) / "ComfyUI" / "custom_nodes" / "comfyui-waxa-studio"
        plugin.mkdir(parents=True)
        kaero = Path(self._tmp.name) / "Kaero"
        kaero.mkdir()
        (kaero / "comfyui.db").write_bytes(b"")
        (kaero / "waxa_studio_auth.json").write_text("{}")

        detected = self._detect(plugin)
        self.assertIsNotNone(detected)
        self.assertEqual(Path(detected), kaero)

    def test_detect_returns_none_without_markers(self) -> None:
        plugin = Path(self._tmp.name) / "ComfyUI" / "custom_nodes" / "comfyui-waxa-studio"
        plugin.mkdir(parents=True)
        self.assertIsNone(self._detect(plugin))


if __name__ == "__main__":
    unittest.main(verbosity=2)
