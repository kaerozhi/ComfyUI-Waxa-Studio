# -*- coding: utf-8 -*-
"""Check that every node in this pack is fully translated.

The rule for this pack, and for every ComfyUI pack: **no node ships untranslated**.
This script is the enforcement. It compares each node's live schema against its
locale files and fails when anything is missing.

Run from the pack folder (no server needed, the schema is read offline):

    D:\\AI\\ComfyUI\\venv\\Scripts\\python.exe -X utf8 check_i18n.py

What "fully translated" means here:

* ``locales/en/nodeDefs.json`` and ``locales/zh/nodeDefs.json`` both exist.
* Every node id the pack registers has an entry in both.
* ``display_name`` and ``description`` are present and non-empty.
* Every input id in the schema appears under ``inputs``.
* Every output index in the schema appears under ``outputs`` (keyed by "0", "1", ...).
* Every input with a fixed option list has ``options`` covering every value.
* No locale carries keys the schema does not have (a stale key means a rename was
  missed, which silently drops that translation at runtime).

Exit code 0 means the pack is clean.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

LANGUAGES = ("en", "zh")


def load_pack() -> types.ModuleType:
    """Import this pack's ``__init__.py`` so its node registry is populated."""
    # ComfyUI must be importable for the real io.Schema to build a schema; only fall
    # back to a stub when this runs on plain CPython. The stub cannot produce a
    # usable schema, so the caller reports that rather than a wall of false alarms.
    if not _comfy_api_available():
        raise SystemExit(
            "comfy_api is not importable. Run this with ComfyUI's interpreter:\n"
            r"  D:\AI\ComfyUI\venv\Scripts\python.exe -X utf8 check_i18n.py"
        )

    spec = importlib.util.spec_from_file_location(
        "waxa_pack", HERE / "__init__.py", submodule_search_locations=[str(HERE)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["waxa_pack"] = module
    spec.loader.exec_module(module)
    return module


def _comfy_api_available() -> bool:
    """Whether ``comfy_api.latest`` can be imported from ComfyUI's checkout."""
    for candidate in (r"D:\AI\ComfyUI",):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)
    try:
        import comfy_api.latest  # noqa: F401
    except ImportError:
        return False
    return True


def read_locale(language: str) -> dict:
    """Read one language's ``nodeDefs.json``, tolerating a missing file."""
    path = HERE / "locales" / language / "nodeDefs.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def option_values(spec) -> list[str]:
    """The fixed option list of one input, or an empty list when it is free text."""
    for attribute in ("options", "values"):
        raw = getattr(spec, attribute, None)
        if raw:
            return [str(getattr(value, "key", value)) for value in raw]
    return []


def check_node(node_id: str, schema, locale: dict) -> list[str]:
    """Return the problems found in one node's locale entry."""
    problems: list[str] = []
    entry = locale.get(node_id)
    if entry is None:
        return [f"no entry for {node_id!r}"]

    for field in ("display_name", "description"):
        if not str(entry.get(field, "")).strip():
            problems.append(f"{node_id}: {field} missing or empty")

    live_inputs = {}
    for spec in getattr(schema, "inputs", []) or []:
        name = getattr(spec, "id", None) or getattr(spec, "name", None)
        if name:
            live_inputs[str(name)] = spec

    translated_inputs = entry.get("inputs", {}) or {}
    for name in live_inputs:
        if name not in translated_inputs:
            problems.append(f"{node_id}: input {name!r} has no translation")
            continue
        if not str(translated_inputs[name].get("name", "")).strip():
            problems.append(f"{node_id}: input {name!r} has no display name")
        options = option_values(live_inputs[name])
        if options:
            translated_options = translated_inputs[name].get("options", {}) or {}
            missing = [value for value in options if value not in translated_options]
            if missing:
                problems.append(f"{node_id}: input {name!r} options untranslated: {missing}")

    for name in translated_inputs:
        if name not in live_inputs:
            problems.append(f"{node_id}: input {name!r} is translated but not in the schema")

    live_outputs = getattr(schema, "outputs", []) or []
    translated_outputs = entry.get("outputs", {}) or {}
    for index in range(len(live_outputs)):
        if str(index) not in translated_outputs:
            problems.append(f"{node_id}: output {index} has no translation")
        elif not str(translated_outputs[str(index)].get("name", "")).strip():
            problems.append(f"{node_id}: output {index} has no display name")
    for key in translated_outputs:
        if not key.isdigit() or int(key) >= len(live_outputs):
            problems.append(f"{node_id}: output {key!r} is translated but not in the schema")

    return problems


def main() -> int:
    pack = load_pack()
    classes = dict(getattr(pack, "NODE_CLASS_MAPPINGS", {}) or {})
    if not classes:
        print("FAIL: the pack registers no nodes")
        return 1

    locales = {language: read_locale(language) for language in LANGUAGES}

    failures: list[str] = []
    for language in LANGUAGES:
        path = HERE / "locales" / language / "nodeDefs.json"
        if not path.exists():
            failures.append(f"missing file: locales/{language}/nodeDefs.json")
        elif not locales[language]:
            failures.append(f"empty or unparsable: locales/{language}/nodeDefs.json")

    print(f"pack registers {len(classes)} node(s): {sorted(classes)}\n")

    for node_id, node_class in sorted(classes.items()):
        try:
            schema = node_class.define_schema()
        except Exception as error:                       # noqa: BLE001
            failures.append(f"{node_id}: define_schema() raised {error!r}")
            continue

        declared = getattr(schema, "node_id", None)
        if declared != node_id:
            failures.append(
                f"{node_id}: registered under {node_id!r} but schema declares {declared!r} "
                "-- locale keys use the schema's id"
            )

        for language in LANGUAGES:
            problems = check_node(node_id, schema, locales[language])
            status = "OK" if not problems else f"{len(problems)} problem(s)"
            print(f"[{language}] {node_id}: {status}")
            for problem in problems:
                print(f"    - {problem}")
            failures.extend(f"[{language}] {problem}" for problem in problems)

    # A key for a node the pack no longer registers is a leftover worth deleting.
    for language in LANGUAGES:
        for node_id in locales[language]:
            if node_id not in classes:
                failures.append(
                    f"[{language}] {node_id!r} is translated but not registered (stale key)"
                )

    print()
    if failures:
        print(f"FAILED: {len(failures)} problem(s)")
        return 1
    print(f"PASSED: every node is translated in {', '.join(LANGUAGES)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
