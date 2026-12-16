"""Minimal ComfyUI folder_paths stub for isolated GitHub Actions test runs."""

from __future__ import annotations

import os
import tempfile

_ROOT = os.environ.get("WAXA_CI_ROOT") or os.path.join(
    tempfile.gettempdir(), "waxa-ci-comfy"
)


def _directory(name: str) -> str:
    path = os.path.join(_ROOT, name)
    os.makedirs(path, exist_ok=True)
    return path


def get_output_directory() -> str:
    return _directory("output")


def get_input_directory() -> str:
    return _directory("input")


def get_temp_directory() -> str:
    return _directory("temp")


def get_user_directory() -> str:
    return _directory("user")
