"""Civitai publish facade.

Settings/MCP/asset-prep/route logic lives in ``civitai_settings`` / ``civitai_mcp`` /
``civitai_assets`` / ``civitai_routes``; this module keeps the shared helpers and
re-exports the names the rest of the plugin and the offline tests reference.
"""
from __future__ import annotations

try:
    from . import waxa_common
except ImportError:  # standalone top-level import
    import waxa_common  # type: ignore


def _common():
    return waxa_common


#: upload_image's documented limit. Held here so offline tests can patch it on the facade.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

try:
    from . import civitai_settings as _settings
    from . import civitai_mcp as _mcp
    from . import civitai_assets as _assets
    from . import civitai_routes as _routes
except ImportError:  # standalone top-level import
    import civitai_settings as _settings
    import civitai_mcp as _mcp
    import civitai_assets as _assets
    import civitai_routes as _routes


def _expose(mod: object) -> None:
    for name in dir(mod):
        if name.startswith("__"):
            continue
        globals()[name] = getattr(mod, name)


_expose(_settings)
_expose(_mcp)
_expose(_assets)
_expose(_routes)

register_routes()

__all__ = ["register_routes"]
