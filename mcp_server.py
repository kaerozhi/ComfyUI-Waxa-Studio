"""Waxa Studio — Stdio MCP Server for AI Agents (v0.8.0).

Zero-dependency JSON-RPC 2.0 Model Context Protocol (MCP) server over stdio.
Allows any MCP-compatible Agent (Antigravity, Claude Code, Codex, Cursor, etc.)
to read creative intent (notes, chapters, missing illustration slots, missing
storyboard shots, reference asset paths) and write/fill generated media back
into Waxa Studio regardless of which backend generated the media.

Run::

    python mcp_server.py --db D:\\AI\\Kaero\\default\\comfyui-waxa-tools\\waxa_studio.db
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

try:
    from .waxa_version import VERSION as PLUGIN_VERSION
except ImportError:  # executed as a script
    try:
        from waxa_version import VERSION as PLUGIN_VERSION  # type: ignore
    except ImportError:
        PLUGIN_VERSION = "0.8.10"


def _db():
    try:
        from . import studio_db
    except ImportError:
        import studio_db  # type: ignore

    return studio_db


def _store():
    try:
        from . import media_store
    except ImportError:
        import media_store  # type: ignore

    return media_store


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_projects",
        "description": "List all active Waxa Studio projects with episode, shot, and asset counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_project_workspace_plan",
        "description": (
            "Get a complete Agent production overview for a project: all missing document illustration/media slots, "
            "all missing empty storyboard shots across episodes, and real local paths of referenced project assets."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "get_episode_plan",
        "description": "Get detailed storyboard production plan (missing shots, coordinates, prompts, ref asset paths, audio cues) for an episode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "upsert_document",
        "description": "Create or update an inspiration note, novel chapter, outline, or script document inside a project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "document_id": {"type": "string", "description": "Omit to create a new document."},
                "kind": {"type": "string", "enum": ["note", "chapter", "script", "outline"]},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "create_document_slot",
        "description": "Create an inline illustration, video, or audio placeholder slot inside a document.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "document_id": {"type": "string"},
                "title": {"type": "string"},
                "kind": {"type": "string", "enum": ["image", "video", "audio"]},
                "prompt": {"type": "string"},
                "ref_asset_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["project_id", "document_id", "title"],
        },
    },
    {
        "name": "fill_document_slot",
        "description": "Register a local generated file (from ComfyUI or any external API) and attach it to a document slot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "slot_id": {"type": "string"},
                "file_path": {"type": "string"},
            },
            "required": ["project_id", "slot_id", "file_path"],
        },
    },
    {
        "name": "import_storyboard_script",
        "description": "Batch-create empty placeholder shots on an episode timeline from Markdown, CSV, or JSON script text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["project_id", "episode_id", "text"],
        },
    },
    {
        "name": "fill_shot_from_file",
        "description": (
            "Register a local generated image/video file and attach it as a new version to a storyboard coordinate "
            "(act, scene, clip) on an episode timeline."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
                "act": {"type": "string"},
                "scene": {"type": "string"},
                "clip": {"type": "string"},
                "clip_mode": {"type": "string", "enum": ["update", "insert"]},
                "title": {"type": "string"},
                "file_path": {"type": "string"},
                "ref_asset_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["project_id", "file_path"],
        },
    },
    {
        "name": "attach_audio_cue",
        "description": "Attach a local audio file (BGM / SFX / Dialogue) to an episode, act, scene, or shot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
                "scope_type": {"type": "string", "enum": ["episode", "act", "scene", "shot"]},
                "scope_key": {"type": "string"},
                "role": {"type": "string", "enum": ["bgm", "sfx", "dialogue"]},
                "title": {"type": "string"},
                "file_path": {"type": "string"},
            },
            "required": ["project_id", "episode_id", "file_path"],
        },
    },
    {
        "name": "list_providers",
        "description": "List configured generation backends (ComfyUI, local import, external APIs).",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    db = _db()
    store = _store()

    if name == "list_projects":
        return {"projects": db.list_projects()}
    if name == "get_project_workspace_plan":
        res = db.get_project_workspace_plan(str(args["project_id"]))
        return res or {"ok": False, "error": "project_not_found"}
    if name == "get_episode_plan":
        res = db.get_episode_production_plan(str(args["project_id"]), str(args.get("episode_id") or ""))
        return res or {"ok": False, "error": "not_found"}
    if name == "upsert_document":
        pid = str(args["project_id"])
        did = str(args.get("document_id") or "").strip()
        if did:
            ok = db.update_document(pid, did, args)
            return {"ok": ok, "document_id": did}
        doc = db.create_document(pid, args)
        return {"ok": True, "document": doc}
    if name == "create_document_slot":
        slot = db.create_document_slot(str(args["project_id"]), str(args["document_id"]), args)
        return {"ok": True, "slot": slot}
    if name == "fill_document_slot":
        reg = store.register_local_file(str(args["file_path"]))
        ok = db.update_document_slot(str(args["project_id"]), str(args["slot_id"]), {"asset_id": reg["id"]})
        return {"ok": ok, "asset_id": reg["id"], "media": reg}
    if name == "import_storyboard_script":
        return db.import_storyboard_script(str(args["project_id"]), str(args["episode_id"]), str(args["text"]))
    if name == "fill_shot_from_file":
        reg = store.register_local_file(str(args["file_path"]))
        target = db.resolve_node_save_target(
            f"[{args['project_id']}]",
            episode_choice=f"[{args['episode_id']}]" if args.get("episode_id") else "",
            act=str(args.get("act") or ""),
            scene=str(args.get("scene") or ""),
            clip=str(args.get("clip") or ""),
            clip_mode=str(args.get("clip_mode") or "update"),
            title=str(args.get("title") or ""),
        )
        attached = db.attach_node_saved_asset(
            target,
            reg["id"],
            asset_refs=args.get("ref_asset_ids") or [],
        )
        return {"ok": True, "asset_id": reg["id"], "attached": attached}
    if name == "attach_audio_cue":
        reg = store.register_local_file(str(args["file_path"]))
        cue = db.add_episode_audio_cue(
            str(args["project_id"]),
            str(args["episode_id"]),
            {
                "scope_type": args.get("scope_type") or "episode",
                "scope_key": args.get("scope_key") or "",
                "role": args.get("role") or "bgm",
                "asset_id": reg["id"],
                "title": args.get("title") or reg["name"],
            },
        )
        return {"ok": True, "cue": cue}
    if name == "list_providers":
        return {"providers": store.list_providers()}
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "waxa-studio-mcp", "version": PLUGIN_VERSION},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SPECS}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        try:
            res = call_tool(tname, targs)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]},
            }
        except Exception as err:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": str(err)}],
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Waxa Studio MCP Server (stdio)")
    parser.add_argument("--db", default="", help="Path to waxa_studio.db")
    parser.add_argument("--output-dir", default="", help="Root media output directory")
    args = parser.parse_args()
    if args.db:
        os.environ["WAXA_STUDIO_DB"] = os.path.abspath(args.db)
    if args.output_dir:
        os.environ["WAXA_OUTPUT_DIR"] = os.path.abspath(args.output_dir)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        resp = handle_rpc_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
