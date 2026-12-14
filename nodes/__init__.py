"""ComfyUI Waxa Tools -- a small pack of purpose-built nodes.

Each feature lives in its own module under ``nodes/`` and exposes a single
``NODES`` mapping plus a ``DISPLAY_NAMES`` mapping. This file collects them and
hands the two mappings ComfyUI expects to ``__init__.py``.

To add a node:

1. Create ``nodes/<your_feature>.py`` with a ``NODES`` dict mapping node id to
   class, and a matching ``DISPLAY_NAMES`` dict.
2. Import it below and append it to ``MODULES``.

Nothing else has to change: registration, error isolation and the loader's
summary are all driven off ``MODULES``.
"""

from __future__ import annotations

from . import model_name  # noqa: F401  (import registers nothing on its own)
from . import save_project_media  # noqa: F401

#: Every feature module, in the order their nodes appear in the node list.
MODULES = (model_name, save_project_media)


def collect() -> tuple[dict, dict]:
    """Gather every module's nodes into the two mappings ComfyUI reads.

    A module whose import or registration raises is reported and skipped rather
    than taking the whole pack down, so one broken feature does not hide the rest.

    Returns:
        ``(class_mappings, display_name_mappings)``.
    """
    classes: dict = {}
    names: dict = {}

    for module in MODULES:
        try:
            module_classes = dict(getattr(module, "NODES", {}) or {})
            module_names = dict(getattr(module, "DISPLAY_NAMES", {}) or {})
        except Exception as error:                       # noqa: BLE001 - pack-level guard
            print(f"[waxa-tools] {getattr(module, '__name__', module)} has no NODES: {error}")
            continue

        for node_id, node_class in module_classes.items():
            if node_id in classes:
                print(f"[waxa-tools] duplicate node id {node_id!r}, keeping the first")
                continue
            classes[node_id] = node_class
            names[node_id] = module_names.get(node_id, node_id)

    return classes, names
