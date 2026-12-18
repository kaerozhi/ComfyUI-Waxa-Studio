"""Waxa asset browser facade.

Query/index/route logic lives in ``assets_query_read`` / ``assets_index`` /
``assets_routes``; this module keeps the shared path helpers and re-exports the
names the rest of the plugin and the offline tests reference.
"""
from __future__ import annotations

import os

try:
    from . import waxa_common
except ImportError:  # standalone top-level import
    import waxa_common  # type: ignore


def _common():
    return waxa_common


def _assets_db_path() -> str:
    override = os.environ.get("WAXA_ASSETS_DB")
    if override:
        return os.path.abspath(override)
    candidate = os.path.join(_common().user_dir(), "comfyui.db")
    if os.path.exists(candidate):
        return candidate
    try:
        from app.database.db import get_db_path

        return get_db_path()
    except Exception:  # noqa: BLE001 - standalone, no ComfyUI asset database
        return ""


def _user_directory() -> str:
    return _common().user_dir()


def _root_prefixes() -> dict[str, str]:
    """Absolute prefixes for the three media roots, each with a trailing separator."""
    def norm(value: str | None) -> str:
        if not value:
            return ""
        value = os.path.abspath(value)
        return value if value.endswith(os.sep) else value + os.sep

    return {
        "output": norm(_common().output_dir()),
        "input": norm(_common().input_dir()),
        "temp": norm(_common().temp_dir()),
    }


try:
    from . import assets_query_read as _read
    from . import assets_index as _index
    from . import assets_routes as _routes
except ImportError:  # standalone top-level import
    import assets_query_read as _read
    import assets_index as _index
    import assets_routes as _routes


def _expose(mod: object) -> None:
    for name in dir(mod):
        if name.startswith("__"):
            continue
        globals()[name] = getattr(mod, name)


_expose(_read)
_expose(_index)
_expose(_routes)

register_routes()

__all__ = ["register_routes"]
