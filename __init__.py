"""ComfyUI Waxa Tools.

A pack of purpose-built nodes that are too small to justify a pack each. Adding a
node means adding one module under ``nodes/`` -- see ``nodes/__init__.py``.
"""

from __future__ import annotations

import os

from .nodes import collect

NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS = collect()

WEB_DIRECTORY = "./web"

from .waxa_version import VERSION as __version__

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

if not NODE_CLASS_MAPPINGS:
    print("[waxa-tools] no nodes were registered -- check nodes/__init__.py MODULES")
else:
    print(f"[waxa-tools] registered {len(NODE_CLASS_MAPPINGS)} node(s): "
          + ", ".join(sorted(NODE_CLASS_MAPPINGS)))

# Routes must never be registered without the access middleware.  Install the
# middleware before any optional route module is imported; if that fails, keep
# the nodes available but disable every HTTP route in this pack (fail closed).
_ROUTES_ALLOWED = True
try:
    from . import waxa_security

    if waxa_security.install_comfyui_security() is None:
        _ROUTES_ALLOWED = False
except Exception as error:  # noqa: BLE001 - report instead of crashing ComfyUI
    _ROUTES_ALLOWED = False
    print(f"[waxa-tools] access security unavailable: {error}")
if not _ROUTES_ALLOWED:
    os.environ["WAXA_DISABLE_ROUTES"] = "1"
    print("[waxa-tools] HTTP routes disabled because access security could not be installed")

# Registering the Civitai routes is independent of the node list: this pack is
# also a UI extension, and a broken publish module must not hide Model Name
# Extractor.
try:
    from . import civitai_publish  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Civitai publish routes unavailable: {error}")

# Asset queries read ComfyUI's assets database directly; they are independent of
# both the node list and the Civitai routes.
try:
    from . import assets_query  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Asset query routes unavailable: {error}")

# Which publish targets exist (Civitai, PicList) is a user setting; the routes
# only store that setting and proxy uploads to the local PicList server.
try:
    from . import publish_targets  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Publish target routes unavailable: {error}")

# Output organisation is optional: it only runs when the user enables it, but a
# broken module must not take the asset browser down with it.
try:
    from . import organize  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Organise routes unavailable: {error}")

# Stitching selected images into one sheet. Needs Pillow, which ComfyUI already
# ships; a missing font only costs the captions.
try:
    from . import montage  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Montage routes unavailable: {error}")

# Cutting and joining selected clips. Needs ffmpeg on PATH or imageio-ffmpeg,
# which ComfyUI installs for its own video nodes.
try:
    from . import stitch  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Video stitch routes unavailable: {error}")

# Projects keep their own tree next to the user directory; nothing here touches
# the asset database, so a broken project file costs nothing but the project.
try:
    from . import projects  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Project routes unavailable: {error}")

# Poster frames for the storyboard: one still per clip instead of one video
# element per clip.
try:
    from . import thumbs  # noqa: F401  (import registers the HTTP routes)
except Exception as error:  # noqa: BLE001 - pack-level guard
    print(f"[waxa-tools] Thumbnail route unavailable: {error}")
