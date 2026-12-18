"""Waxa Studio — Project, Episode, Storyboard Shot, Asset & NLE Export Routes.

Replaces the lightweight JSON project store with SQLite-backed Waxa Studio
(``studio_db.py`` + ``studio_nle.py``). Every media reference points to an
existing ComfyUI asset by ``asset_id`` — no standalone project folders.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from typing import Any

from aiohttp import web

try:
    from . import waxa_version
except ImportError:  # standalone top-level import
    import waxa_version  # type: ignore

ROUTE_PREFIX = "/waxa/projects"
_ROUTES_REGISTERED = False


def _db():
    try:
        from . import studio_db
    except ImportError:
        import studio_db  # type: ignore

    return studio_db


def _nle():
    try:
        from . import studio_nle
    except ImportError:
        import studio_nle  # type: ignore

    return studio_nle


def _common():
    try:
        from . import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _security():
    try:
        from . import waxa_security
    except ImportError:
        import waxa_security  # type: ignore

    return waxa_security


def _assets_query():
    try:
        from . import assets_query
    except ImportError:
        import assets_query  # type: ignore

    return assets_query


# Local resource ids (proj/ep/shot/sa/doc/slot/cut/pub/ac/...) match the
# ``prefix_hex8`` shape; ComfyUI asset ids are UUIDs and are NOT validated here.
_NOT_FOUND_CODES = {
    "project_not_found",
    "episode_not_found",
    "shot_not_found",
    "studio_asset_not_found",
    "target_project_not_found",
    "target_episode_not_found",
    "group_not_found",
    "inspiration_not_found",
}


def _invalid_id(value: Any, code: str) -> web.Response | None:
    """Return a 400 response when ``value`` is a non-empty but malformed local id."""
    raw = _common().clean_id(value)
    if raw and not _common().is_local_id(raw):
        return web.json_response({"error": code}, status=400)
    return None


def _keyerror_response(error: KeyError) -> web.Response:
    """Map a DB-layer KeyError to 404 for missing resources, 400 otherwise."""
    code = str(error.args[0] if error.args else error).strip("'\"")
    return web.json_response({"error": code}, status=404 if code in _NOT_FOUND_CODES else 400)


def _stitch_module():
    try:
        from . import stitch
    except ImportError:
        import stitch  # type: ignore

    return stitch


def _view_url(path: str) -> str | None:
    return _db().view_url(path)


def _suffix_kind(path: str) -> str:
    try:
        try:
            from .assets_query import EXTENSION_GROUPS
        except ImportError:
            from assets_query import EXTENSION_GROUPS  # type: ignore
    except Exception:  # noqa: BLE001
        return "other"
    lowered = (path or "").lower()
    for kind, suffixes in EXTENSION_GROUPS.items():
        if lowered.endswith(tuple(suffixes)):
            return kind
    return "other"


# ---------------------------------------------------------------------- routes


async def projects_list(_request: web.Request) -> web.Response:
    try:
        include_archived = (_request.query.get("include_archived") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        items = await asyncio.to_thread(
            _db().list_projects, include_archived=include_archived
        )
        # Keep both keys so the asset manager's "add to project" dialog and the
        # Studio UI both read cleanly.
        summaries = [
            {
                **item,
                "name": item["title"],
                "episodes": item["episode_count"],
                "clips": item["shot_count"],
                "resources": item["asset_count"],
            }
            for item in items
        ]
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="read_failed", public="项目列表读取失败，请稍后重试。", status=500
        )
    return web.json_response({"projects": summaries}, headers={"Cache-Control": "no-store"})


async def project_choices(_request: web.Request) -> web.Response:
    choices = await asyncio.to_thread(_db().list_node_project_choices)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})


async def studio_asset_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or ""
    audio_only = (request.query.get("audio_only") or "").strip().lower() in ("1", "true", "yes")
    structured = (request.query.get("structured") or "").strip().lower() in ("1", "true", "yes")
    media_kind = (request.query.get("media_kind") or ("audio" if audio_only else "all")).strip().lower()
    choices = await asyncio.to_thread(_db().list_studio_asset_choices, project, audio_only=audio_only)
    payload: dict[str, Any] = {"choices": choices}
    if structured:
        payload["items"] = await asyncio.to_thread(
            _db().list_studio_assets_structured, project, media_kind=media_kind
        )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def project_upload_studio_asset(request: web.Request) -> web.Response:
    """Upload an allowed image/audio/video file into a project's studio assets.

    The multipart body is spooled to a temporary file instead of being loaded
    into memory.  Only known media signatures with a matching extension are
    accepted; HTML, SVG, scripts and other browser-executable formats are
    rejected before anything enters the output library.
    """
    db = _db()
    project_raw = ""
    asset_type = "style_ref"
    custom_name = ""
    orig_filename = ""
    temp_path = ""
    head = b""
    size_bytes = 0
    max_bytes = _common().MAX_UPLOAD_BYTES

    async def spool(part: Any, root: str) -> tuple[str, int, bytes]:
        fd, path = tempfile.mkstemp(prefix="waxa-upload-", suffix=".part", dir=root)
        os.close(fd)
        total = 0
        prefix = bytearray()
        try:
            with open(path, "wb") as fp:
                while True:
                    chunk = await part.read_chunk(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("too_large")
                    if len(prefix) < 64:
                        prefix.extend(chunk[: 64 - len(prefix)])
                    fp.write(chunk)
            if total == 0:
                raise ValueError("file_required")
            return path, total, bytes(prefix)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise

    try:
        reader = await request.multipart()
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "project":
                project_raw = (await part.text()).strip()
            elif part.name == "type":
                asset_type = (await part.text()).strip()[:80] or "style_ref"
            elif part.name == "name":
                custom_name = (await part.text()).strip()[:80]
            elif part.name == "file":
                if temp_path:
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass
                    return web.json_response({"error": "single_file_required"}, status=400)
                raw_name = str(part.filename or "upload.bin").replace("\\", "/")
                orig_filename = raw_name.rsplit("/", 1)[-1].strip()
                try:
                    temp_path, size_bytes, head = await spool(part, _common().output_dir())
                except ValueError as error:
                    code = str(error)
                    status = 413 if code == "too_large" else 400
                    limit_mb = _common().UPLOAD_LIMIT_MB
                    return web.json_response(
                        {
                            "error": code,
                            "message": (
                                f"单个上传文件不能超过 {limit_mb} MB。"
                                if status == 413
                                else "请选择有效文件。"
                            ),
                        },
                        status=status,
                    )
    except Exception as error:  # noqa: BLE001 - aiohttp multipart errors share no stable base
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        if getattr(error, "status", 0) == 413:
            limit_mb = _common().UPLOAD_LIMIT_MB
            return web.json_response(
                {"error": "too_large", "message": f"单个上传文件不能超过 {limit_mb} MB。"},
                status=413,
            )
        return web.json_response({"error": "invalid_upload"}, status=400)

    project_id = db.parse_project_choice(project_raw)
    asset_type = db._normalize_studio_asset_type(asset_type, default="style_ref")
    if not project_id:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return web.json_response({"error": "project_required"}, status=400)
    if not temp_path or not orig_filename:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return web.json_response({"error": "file_required"}, status=400)

    media = _security().detect_media_file(head)
    if media is None or not _security().filename_matches_media(orig_filename, media):
        try:
            os.remove(temp_path)
        except OSError:
            pass
        return web.json_response(
            {
                "error": "unsupported_file_type",
                "message": "仅支持内容与扩展名一致的常见图片、音频或视频文件；不支持 HTML、SVG 和脚本。",
            },
            status=415,
        )
    kind, mime, _allowed_extensions = media

    proj = db.get_project_full(project_id)
    if not proj:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        return web.json_response({"error": "project_not_found"}, status=404)

    type_folder = db._STUDIO_TYPE_LABELS.get(asset_type, asset_type)
    out_root = _common().output_dir()
    dest_dir = os.path.join(
        out_root,
        "Settings",
        db._safe_path_segment(str(proj.get("title") or "Project"), "Project"),
        db._safe_path_segment(type_folder, "其他"),
    )
    os.makedirs(dest_dir, exist_ok=True)
    stem, ext = os.path.splitext(orig_filename)
    safe_stem = db._safe_path_segment(stem, "ref")
    ext = ext.lower() or ".png"

    def _save_and_register() -> dict[str, Any]:
        os.makedirs(dest_dir, exist_ok=True)
        with open(temp_path, "rb") as source:
            dest_path = ""
            idx = 0
            while True:
                candidate = os.path.join(
                    dest_dir,
                    f"{safe_stem}{ext}" if idx == 0 else f"{safe_stem}_{idx}{ext}",
                )
                try:
                    fd = os.open(
                        candidate,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                        0o644,
                    )
                except FileExistsError:
                    idx += 1
                    continue
                dest_path = candidate
                try:
                    with os.fdopen(fd, "wb") as target:
                        shutil.copyfileobj(source, target, length=1024 * 1024)
                except Exception:
                    try:
                        os.remove(dest_path)
                    except OSError:
                        pass
                    raise
                break
        asset_id = ""
        try:
            from app.assets.services.ingest import register_file_in_place
            res = register_file_in_place(dest_path, os.path.basename(dest_path), ["output", "studio_ref", type_folder], mime)
            raw_id = getattr(getattr(res, "ref", None), "id", None) or getattr(getattr(res, "asset", None), "id", None)
            if raw_id:
                asset_id = str(raw_id)
                _common().strip_upload_tag(asset_id)
        except Exception:  # noqa: BLE001
            asset_id = ""
        if not asset_id:
            asset_id = db._find_or_register_asset_id(dest_path)
        title_name = (custom_name or stem or os.path.basename(dest_path)).strip()[:80]
        created = db.create_studio_asset(
            project_id,
            {"type": asset_type, "name": title_name, "active_asset_id": asset_id},
        )
        media = db.resolve_media_map([asset_id]).get(asset_id) if asset_id else None
        return {
            "id": created["id"],
            "type": asset_type,
            "type_label": db._STUDIO_TYPE_LABELS.get(asset_type, asset_type),
            "name": title_name,
            "active_asset_id": asset_id,
            "media": media,
        }

    try:
        item = await asyncio.to_thread(_save_and_register)
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass
    return web.json_response(
        {"ok": True, "item": item, "media_kind": kind, "size": size_bytes},
        headers={"Cache-Control": "no-store"},
    )


async def studio_audio_choices(request: web.Request) -> web.Response:
    project = request.query.get("project") or ""
    choices = await asyncio.to_thread(_db().list_studio_audio_choices, project)
    return web.json_response({"choices": choices}, headers={"Cache-Control": "no-store"})


async def project_audio_cues(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if action == "create":
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        cue = await asyncio.to_thread(_db().add_episode_audio_cue, project_id, episode_id, payload)
        return web.json_response({"ok": True, "cue": cue}, status=201)
    if action == "delete":
        cue_id = str(payload.get("cue_id") or "").strip()
        if not cue_id:
            return web.json_response({"error": "cue_id_required"}, status=400)
        resp = _invalid_id(cue_id, "invalid_cue_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(_db().delete_episode_audio_cue, project_id, cue_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_import_script(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    raw_text = str(payload.get("text") or payload.get("script") or "")
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id") or _invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    res = await asyncio.to_thread(_db().import_storyboard_script, project_id, episode_id, raw_text)
    return web.json_response(res, status=200 if res.get("ok") else 400, headers={"Cache-Control": "no-store"})


async def project_plan(request: web.Request) -> web.Response:
    project_id = (request.query.get("project_id") or request.query.get("id") or "").strip()
    episode_id = (request.query.get("episode_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if episode_id:
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    if episode_id:
        plan = await asyncio.to_thread(_db().get_episode_production_plan, project_id, episode_id)
    elif (request.query.get("scope") or "").strip().lower() == "workspace":
        plan = await asyncio.to_thread(_db().get_project_workspace_plan, project_id)
    else:
        plan = await asyncio.to_thread(_db().get_episode_production_plan, project_id, "")
    if plan is None:
        return web.json_response({"error": "not_found"}, status=404)
    return web.json_response(plan, headers={"Cache-Control": "no-store"})


async def project_documents(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    db = _db()
    if action == "create":
        doc = await asyncio.to_thread(db.create_document, project_id, payload)
        return web.json_response({"ok": True, "document": doc}, status=201)
    if action == "update":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.update_document, project_id, doc_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_document, project_id, doc_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "create_slot":
        doc_id = str(payload.get("document_id") or "").strip()
        if not doc_id:
            return web.json_response({"error": "document_id_required"}, status=400)
        resp = _invalid_id(doc_id, "invalid_document_id")
        if resp:
            return resp
        slot = await asyncio.to_thread(db.create_document_slot, project_id, doc_id, payload)
        return web.json_response({"ok": True, "slot": slot}, status=201)
    if action == "update_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        resp = _invalid_id(slot_id, "invalid_slot_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.update_document_slot, project_id, slot_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete_slot":
        slot_id = str(payload.get("slot_id") or "").strip()
        if not slot_id:
            return web.json_response({"error": "slot_id_required"}, status=400)
        resp = _invalid_id(slot_id, "invalid_slot_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_document_slot, project_id, slot_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "promote":
        doc_id = str(payload.get("document_id") or "").strip()
        episode_id = str(payload.get("episode_id") or "").strip()
        if not doc_id or not episode_id:
            return web.json_response({"error": "document_and_episode_required"}, status=400)
        resp = _invalid_id(doc_id, "invalid_document_id") or _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        res = await asyncio.to_thread(db.promote_document_to_storyboard, project_id, doc_id, episode_id)
        return web.json_response(res, status=200 if res.get("ok") else 400)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_cuts(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if action == "create":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        episode_id = str(payload.get("episode_id") or "").strip() or None
        if episode_id:
            resp = _invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        title = str(payload.get("title") or "外部成片").strip()[:120]
        try:
            duration_sec = float(payload.get("duration_sec") or 0.0)
        except (TypeError, ValueError):
            duration_sec = 0.0
        cut = await asyncio.to_thread(_db().record_cut, project_id, episode_id, title, asset_id, duration_sec)
        return web.json_response({"ok": True, "cut": cut}, status=201)
    if action == "scan":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        try:
            res = await asyncio.to_thread(_db().sync_project_cuts_from_directory, project_id, episode_id=episode_id)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response(res)
    if action == "scan_preview":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        try:
            res = await asyncio.to_thread(_db().scan_episode_cuts_directory, project_id, episode_id)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response(res)
    if action == "confirm_scan":
        episode_id = str(payload.get("episode_id") or "").strip()
        if episode_id:
            resp = _invalid_id(episode_id, "invalid_episode_id")
            if resp:
                return resp
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        try:
            res = await asyncio.to_thread(_db().confirm_scanned_cuts, project_id, episode_id, items)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response(res)
    cut_id = str(payload.get("cut_id") or "").strip()
    if not cut_id:
        return web.json_response({"error": "project_and_cut_required"}, status=400)
    resp = _invalid_id(cut_id, "invalid_cut_id")
    if resp:
        return resp
    if action == "delete":
        ok = await asyncio.to_thread(_db().delete_cut, project_id, cut_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "set_active_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        ok = await asyncio.to_thread(_db().set_cut_active_version, project_id, cut_id, asset_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def episode_choices(request: web.Request) -> web.Response:
    project = (request.query.get("project") or "").strip()
    choices = await asyncio.to_thread(_db().list_episode_choices, project)
    payload: dict[str, Any] = {"choices": choices}
    if (request.query.get("structured") or "").strip().lower() in ("1", "true", "yes"):
        payload["items"] = await asyncio.to_thread(_db().list_episode_options, project)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def project_get(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    view = (request.query.get("view") or "").strip().lower()
    if view in {"summary", "brief", "light"}:
        proj = await asyncio.to_thread(_db().get_project_summary, project_id)
    else:
        include_archived = (request.query.get("include_archived") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        episode_id = (request.query.get("episode_id") or "").strip()
        proj = await asyncio.to_thread(
            _db().get_project_full, project_id, include_archived=include_archived, episode_id=episode_id
        )
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    # Compat alias `name` for older callers
    proj.setdefault("name", proj["title"])
    return web.json_response(proj, headers={"Cache-Control": "no-store"})


async def project_summary(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    proj = await asyncio.to_thread(_db().get_project_summary, project_id)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    proj.setdefault("name", proj["title"])
    return web.json_response(proj, headers={"Cache-Control": "no-store"})


async def project_create(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        payload = {}
    if "name" in payload and "title" not in payload:
        payload["title"] = payload["name"]
    try:
        proj = await asyncio.to_thread(_db().create_project, payload)
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="write_failed", public="项目创建失败，请稍后重试。", status=500
        )
    return web.json_response(proj, status=201, headers={"Cache-Control": "no-store"})


async def project_update(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    try:
        proj = await asyncio.to_thread(_db().update_project, project_id, payload)
    except KeyError as error:
        return _keyerror_response(error)
    if proj is None:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response(proj, headers={"Cache-Control": "no-store"})


async def project_delete(request: web.Request) -> web.Response:
    project_id = (request.query.get("id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    removed = await asyncio.to_thread(_db().delete_project, project_id)
    if not removed:
        return web.json_response({"error": "project_not_found"}, status=404)
    return web.json_response({"deleted": project_id}, headers={"Cache-Control": "no-store"})


async def project_episodes(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp

    db = _db()
    if action == "create":
        try:
            ep = await asyncio.to_thread(db.create_episode, project_id, payload)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response({"ok": True, "episode": ep}, status=201)
    episode_id = str(payload.get("episode_id") or "").strip()
    if not episode_id:
        return web.json_response({"error": "episode_id_required"}, status=400)
    resp = _invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    if action == "update":
        try:
            ok = await asyncio.to_thread(db.update_episode, project_id, episode_id, payload)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "update_publish":
        ok = await asyncio.to_thread(db.update_episode_publish, project_id, episode_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "save_publication":
        try:
            pub = await asyncio.to_thread(db.save_episode_publication, project_id, episode_id, payload)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response({"ok": True, "publication": pub})
    if action == "delete_publication":
        pub_id = str(payload.get("publication_id") or "").strip()
        if not pub_id:
            return web.json_response({"error": "publication_id_required"}, status=400)
        resp = _invalid_id(pub_id, "invalid_publication_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.delete_episode_publication, project_id, episode_id, pub_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_episode, project_id, episode_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_shots(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp

    db = _db()
    if action == "create":
        episode_id = str(payload.get("episode_id") or "").strip()
        if not episode_id:
            return web.json_response({"error": "episode_id_required"}, status=400)
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        try:
            shot = await asyncio.to_thread(db.create_shot, project_id, episode_id, payload)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response({"ok": True, "shot": shot}, status=201)
    if action == "reorder":
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_ids = payload.get("shot_ids")
        if not episode_id or not isinstance(shot_ids, list):
            return web.json_response({"error": "bad_input"}, status=400)
        await asyncio.to_thread(db.reorder_shots, project_id, episode_id, [str(i) for i in shot_ids])
        return web.json_response({"ok": True})
    if action == "delete_batch":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "shot_ids_required"}, status=400)
        removed = await asyncio.to_thread(db.delete_shots_batch, project_id, [str(i) for i in shot_ids])
        return web.json_response({"ok": True, "removed": removed})
    if action == "archive_batch":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "shot_ids_required"}, status=400)
        archived = bool(payload.get("archived", True))
        changed = await asyncio.to_thread(db.archive_shots_batch, project_id, [str(i) for i in shot_ids], archived)
        return web.json_response({"ok": True, "changed": changed})
    if action in ("dissolve_group", "archive_group", "delete_group"):
        episode_id = str(payload.get("episode_id") or "").strip()
        level = str(payload.get("level") or "scene").lower()
        act = str(payload.get("act") or "").strip()
        scene = str(payload.get("scene") or "").strip()
        if not episode_id or level not in ("act", "scene") or not act:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
        if action == "dissolve_group":
            res = await asyncio.to_thread(db.dissolve_group, project_id, episode_id, level, act, scene)
            if not res.get("ok"):
                return web.json_response({"error": res.get("error", "dissolve_failed")}, status=404)
            return web.json_response({"ok": True})
        if action == "archive_group":
            res = await asyncio.to_thread(db.archive_group, project_id, episode_id, level, act, scene)
            return web.json_response({"ok": True, **res})
        removed = await asyncio.to_thread(db.delete_group, project_id, episode_id, level, act, scene)
        return web.json_response({"ok": True, "removed": removed})
    if action == "merge_versions":
        shot_ids = payload.get("shot_ids")
        if not isinstance(shot_ids, list) or len(shot_ids) < 2:
            return web.json_response({"error": "at_least_two_shots_required"}, status=400)
        res = await asyncio.to_thread(db.merge_shots_to_versions, project_id, [str(i) for i in shot_ids])
        if not res:
            return web.json_response({"error": "merge_failed"}, status=400)
        return web.json_response({"ok": True, **res})
    if action == "split":
        episode_id = str(payload.get("episode_id") or "").strip()
        after_shot_id = str(payload.get("after_shot_id") or "").strip()
        level = str(payload.get("level") or "scene").lower()
        if not episode_id or not after_shot_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _invalid_id(episode_id, "invalid_episode_id") or _invalid_id(after_shot_id, "invalid_shot_id")
        if resp:
            return resp
        await asyncio.to_thread(db.split_at_shot, project_id, episode_id, after_shot_id, level)
        return web.json_response({"ok": True})
    if action in ("link_long_take", "unlink_long_take"):
        episode_id = str(payload.get("episode_id") or "").strip()
        left_id = str(payload.get("left_shot_id") or "").strip()
        right_id = str(payload.get("right_shot_id") or "").strip()
        if not episode_id or not left_id or not right_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _invalid_id(episode_id, "invalid_episode_id") or _invalid_id(left_id, "invalid_shot_id") or _invalid_id(right_id, "invalid_shot_id")
        if resp:
            return resp
        fn = db.link_long_take if action == "link_long_take" else db.unlink_long_take
        try:
            res = await asyncio.to_thread(fn, project_id, episode_id, left_id, right_id)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **res})
    if action in ("move", "copy"):
        episode_id = str(payload.get("episode_id") or "").strip()
        shot_ids = payload.get("shot_ids")
        if not episode_id or not isinstance(shot_ids, list) or not shot_ids:
            return web.json_response({"error": "bad_input"}, status=400)
        target_project_id = str(payload.get("target_project_id") or project_id).strip() or project_id
        target_episode_id = str(payload.get("target_episode_id") or episode_id).strip() or episode_id
        after_shot_id = str(payload.get("after_shot_id") or "").strip()
        resp = (
            _invalid_id(episode_id, "invalid_episode_id")
            or _invalid_id(target_project_id, "invalid_project_id")
            or _invalid_id(target_episode_id, "invalid_episode_id")
        )
        if resp:
            return resp
        if after_shot_id:
            resp = _invalid_id(after_shot_id, "invalid_shot_id")
            if resp:
                return resp
        split_new_group = payload.get("split_new_group", True)
        split_level = str(payload.get("split_level") or "scene").lower()
        try:
            count = await asyncio.to_thread(
                db.place_shots,
                project_id,
                episode_id,
                [str(i) for i in shot_ids],
                str(payload.get("act") or "第一幕"),
                str(payload.get("scene") or "SCN 1"),
                int(payload.get("clip") or 1),
                mode=action,
                target_project_id=target_project_id,
                target_episode_id=target_episode_id,
                after_shot_id=after_shot_id,
                split_new_group=bool(split_new_group),
                split_level=split_level,
            )
        except KeyError as error:
            code = str(error.args[0] if error.args else error).strip("'\"")
            message = {
                "target_project_not_found": "目标项目不存在或已归档。",
                "target_episode_not_found": "目标单集不存在或不属于目标项目。",
            }.get(code, "目标位置无效。")
            return web.json_response({"error": code, "message": message}, status=404)
        except ValueError as error:
            msg = _common().public_validation_message(error, public="目标位置参数无效。")
            return web.json_response({"error": "invalid_target", "message": msg}, status=400)
        return web.json_response(
            {
                "ok": True,
                "count": count,
                "target_project_id": target_project_id,
                "target_episode_id": target_episode_id,
            }
        )
    if action == "replace_asset":
        shot_id = str(payload.get("shot_id") or "").strip()
        asset_id = str(payload.get("asset_id") or "").strip()
        if not shot_id or not asset_id:
            return web.json_response({"error": "bad_input"}, status=400)
        resp = _invalid_id(shot_id, "invalid_shot_id")
        if resp:
            return resp
        try:
            res = await asyncio.to_thread(db.replace_shot_asset, project_id, shot_id, asset_id)
        except KeyError:
            return web.json_response({"error": "shot_not_found"}, status=404)
        return web.json_response({"ok": True, **res})

    shot_id = str(payload.get("shot_id") or "").strip()
    if not shot_id:
        return web.json_response({"error": "shot_id_required"}, status=400)
    resp = _invalid_id(shot_id, "invalid_shot_id")
    if resp:
        return resp
    if action == "update":
        ok = await asyncio.to_thread(db.update_shot, project_id, shot_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "add_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        try:
            ver = await asyncio.to_thread(
                db.add_shot_version,
                shot_id,
                asset_id,
                project_id=project_id,
                feedback=str(payload.get("feedback") or ""),
                workflow_name=str(payload.get("workflow_name") or ""),
            )
        except KeyError:
            return web.json_response({"error": "shot_not_found"}, status=404)
        return web.json_response({"ok": True, "version": ver})
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_shot, project_id, shot_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_studio_assets(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "create").lower()
    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp

    db = _db()
    if action == "create":
        try:
            item = await asyncio.to_thread(db.create_studio_asset, project_id, payload)
        except KeyError as error:
            return _keyerror_response(error)
        return web.json_response({"ok": True, "asset": item}, status=201)
    if action == "group":
        ids = payload.get("studio_asset_ids") or []
        parent_id = str(payload.get("parent_id") or "").strip()
        if not isinstance(ids, list) or not ids:
            return web.json_response({"error": "studio_asset_ids_required"}, status=400)
        try:
            res = await asyncio.to_thread(db.group_studio_assets, project_id, [str(i) for i in ids], parent_id=parent_id)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **res})
    if action == "merge":
        ids = payload.get("studio_asset_ids") or []
        if not isinstance(ids, list) or len(ids) < 2:
            return web.json_response({"error": "need_at_least_two_assets"}, status=400)
        try:
            merged = await asyncio.to_thread(
                db.merge_studio_assets,
                project_id,
                [str(i) for i in ids],
                name=payload.get("name"),
            )
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        return web.json_response({"ok": True, **merged})
    if action == "bulk_type":
        ids = [str(i) for i in (payload.get("studio_asset_ids") or []) if i]
        kind = str(payload.get("type") or "").strip()
        if not ids or not kind:
            return web.json_response({"error": "ids_and_type_required"}, status=400)
        for sid in ids:
            await asyncio.to_thread(db.update_studio_asset, project_id, sid, {"type": kind})
        return web.json_response({"ok": True, "updated": len(ids)})
    if action == "bulk_delete":
        ids = [str(i) for i in (payload.get("studio_asset_ids") or []) if i]
        for sid in ids:
            await asyncio.to_thread(db.delete_studio_asset, project_id, sid)
        return web.json_response({"ok": True, "deleted": len(ids)})

    studio_asset_id = str(payload.get("studio_asset_id") or "").strip()
    if not studio_asset_id:
        return web.json_response({"error": "studio_asset_id_required"}, status=400)
    resp = _invalid_id(studio_asset_id, "invalid_studio_asset_id")
    if resp:
        return resp
    if action == "update":
        ok = await asyncio.to_thread(db.update_studio_asset, project_id, studio_asset_id, payload)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "remove_version":
        version_id = str(payload.get("version_id") or "").strip()
        if not version_id:
            return web.json_response({"error": "version_id_required"}, status=400)
        resp = _invalid_id(version_id, "invalid_version_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(db.remove_studio_asset_version, project_id, studio_asset_id, version_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "set_default":
        child_id = str(
            payload.get("default_asset_id")
            or payload.get("default_child_id")
            or ""
        ).strip()
        if not child_id:
            return web.json_response({"error": "default_asset_id_required"}, status=400)
        resp = _invalid_id(child_id, "invalid_studio_asset_id")
        if resp:
            return resp
        ok = await asyncio.to_thread(
            db.set_studio_asset_default_child,
            project_id,
            studio_asset_id,
            child_id,
        )
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "add_version":
        asset_id = str(payload.get("asset_id") or "").strip()
        if not asset_id:
            return web.json_response({"error": "asset_id_required"}, status=400)
        try:
            ver = await asyncio.to_thread(
                db.add_studio_asset_version,
                studio_asset_id,
                asset_id,
                state_label=str(payload.get("state_label") or "默认"),
                notes=str(payload.get("notes") or ""),
            )
        except KeyError:
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response({"ok": True, "version": ver})
    if action in ("move", "copy"):
        target_pid = str(payload.get("target_project_id") or "").strip()
        target_eid = str(payload.get("target_episode_id") or "").strip()
        fn = db.move_studio_asset if action == "move" else db.copy_studio_asset
        try:
            res = await asyncio.to_thread(fn, project_id, studio_asset_id, target_pid, target_eid)
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        except KeyError:
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response({"ok": True, "asset": res})
    if action == "delete":
        ok = await asyncio.to_thread(db.delete_studio_asset, project_id, studio_asset_id)
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "delete_file":
        def _delete_with_media() -> dict[str, Any]:
            media_ids = db.studio_asset_media_ids(project_id, studio_asset_id)
            blocked = set(
                db.asset_ids_referenced_outside_studio_asset(
                    project_id, studio_asset_id
                )
            )
            if not db.delete_studio_asset(project_id, studio_asset_id):
                return {"ok": False}
            results: list[dict[str, Any]] = []
            assets_query = _assets_query()
            for aid in media_ids:
                if aid in blocked:
                    results.append({
                        "asset_id": aid,
                        "deleted": False,
                        "file_removed": False,
                        "reason": "referenced_elsewhere",
                    })
                    continue
                try:
                    res = assets_query._delete_sync(aid, True)
                except Exception as error:  # noqa: BLE001 - report per-file failure
                    _common().log_exception("delete_sync", error)
                    res = {"error": "delete_failed", "reason": "删除失败，请稍后重试。"}
                results.append({"asset_id": aid, **res})
            return {"ok": True, "media": results}

        result = await asyncio.to_thread(_delete_with_media)
        if not result.get("ok"):
            return web.json_response({"error": "studio_asset_not_found"}, status=404)
        return web.json_response(result)
    return web.json_response({"error": "unknown_action"}, status=400)


async def project_add_clips(request: web.Request) -> web.Response:
    """Attach selected library assets into a project's episode shots or studio assets."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("id") or payload.get("project_id") or "").strip()
    if not project_id:
        return web.json_response({"error": "id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    asset_ids = payload.get("asset_ids")
    if isinstance(asset_ids, str):
        asset_ids = [asset_ids]
    if not isinstance(asset_ids, list) or not asset_ids:
        return web.json_response({"error": "asset_ids_required"}, status=400)

    episode_id = str(payload.get("episode_id") or "").strip()
    if episode_id:
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    def _run() -> dict[str, Any]:
        db = _db()
        target_kind = db._normalize_studio_asset_type(
            str(payload.get("target_kind") or "shot").strip(), default="shot"
        )
        proj = db.get_project_summary(project_id)
        if not proj:
            raise KeyError("project_not_found")
        ep_id = episode_id
        if not ep_id:
            eps = proj.get("episodes") or []
            if eps:
                ep_id = eps[0]["id"]
            else:
                ep_id = db.create_episode(project_id, {"code": "EP01", "title": "第一集"})["id"]
        position: tuple[str, str, int] | None = None
        if any(key in payload for key in ("act", "scene", "clip")):
            act_raw = payload.get("act")
            act_value = (
                "1"
                if act_raw is None or str(act_raw).strip() == ""
                else str(act_raw).strip()
            )
            scene_raw = payload.get("scene")
            scene_value = (
                "SCN 1"
                if scene_raw is None or str(scene_raw).strip() == ""
                else str(scene_raw).strip()
            )
            try:
                clip_raw = payload.get("clip")
                clip_value = int(clip_raw) if clip_raw not in (None, "") else 1
            except (TypeError, ValueError):
                raise ValueError("invalid_clip") from None
            position = (act_value, scene_value, clip_value)
        media = db.resolve_media_map([str(i) for i in asset_ids])
        added = 0
        shot_ids: list[str] = []
        for aid in asset_ids:
            sid = str(aid or "").strip()
            if not sid:
                continue
            info = media.get(sid) or {}
            title = str(info.get("name") or "素材").rsplit(".", 1)[0][:60]
            if target_kind in db._STUDIO_TYPE_LABELS:
                db.create_studio_asset(
                    project_id,
                    {"type": target_kind, "name": title, "active_asset_id": sid},
                )
            else:
                shot_payload: dict[str, Any] = {"title": title, "asset_id": sid}
                if info.get("kind") == "image":
                    shot_payload["seconds"] = 3.0
                created = db.create_shot(
                    project_id,
                    ep_id,
                    shot_payload,
                )
                if created and created.get("id"):
                    shot_ids.append(created["id"])
            added += 1
        if shot_ids and position is not None:
            act_value, scene_value, clip_value = position
            try:
                db.place_shots(
                    project_id,
                    ep_id,
                    shot_ids,
                    act_value,
                    scene_value,
                    clip_value,
                    mode="move",
                )
            except Exception:
                # Do not leave orphan imported shots when the requested
                # position is rejected by the placement layer.
                db.delete_shots_batch(project_id, shot_ids)
                raise
        return {"ok": True, "added": added, "episode_id": ep_id, "shot_ids": shot_ids}

    try:
        res = await asyncio.to_thread(_run)
    except KeyError as error:
        return _keyerror_response(error)
    except ValueError as error:
        msg = _common().public_validation_message(error)
        return web.json_response({"error": "invalid_parameter", "message": msg}, status=400)
    return web.json_response(res, headers={"Cache-Control": "no-store"})


async def project_sync_dir(request: web.Request) -> web.Response:
    """Scan Output/Projects/<project>/<episode>/ and sync matching clips into the episode."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id") or _invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    try:
        res = await asyncio.to_thread(_db().sync_episode_from_directory, project_id, episode_id)
    except KeyError as error:
        return _keyerror_response(error)
    return web.json_response(res)


async def project_reconcile(request: web.Request) -> web.Response:
    """Preview (dry_run) or execute 3-way directory reconciliation for an episode."""
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or payload.get("id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    if not project_id or not episode_id:
        return web.json_response({"error": "project_and_episode_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id") or _invalid_id(episode_id, "invalid_episode_id")
    if resp:
        return resp
    action = str(payload.get("action") or "reconcile").strip().lower()
    try:
        if action == "normalize":
            res = await asyncio.to_thread(
                _db().normalize_episode_filenames,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                rename_archived=bool(payload.get("rename_archived", True)),
            )
        else:
            res = await asyncio.to_thread(
                _db().reconcile_episode,
                project_id,
                episode_id,
                dry_run=bool(payload.get("dry_run", True)),
                import_matched=bool(payload.get("import_matched", True)),
                migrate_shots=bool(payload.get("migrate_shots", True)),
                copy_shared=bool(payload.get("copy_shared", False)),
                archive_unmatched=bool(payload.get("archive_unmatched", True)),
            )
    except KeyError as error:
        return _keyerror_response(error)
    return web.json_response(res)


async def project_export(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    project_id = str(payload.get("project_id") or "").strip()
    episode_id = str(payload.get("episode_id") or "").strip()
    export_act = str(payload.get("act") or "").strip()
    export_scene = str(payload.get("scene") or "").strip()
    fmt = str(payload.get("format") or "fcp7_xml").lower()
    if not project_id:
        return web.json_response({"error": "project_id_required"}, status=400)
    resp = _invalid_id(project_id, "invalid_project_id")
    if resp:
        return resp
    if episode_id:
        resp = _invalid_id(episode_id, "invalid_episode_id")
        if resp:
            return resp
    try:
        fps = int(payload.get("fps") or 24)
    except (TypeError, ValueError):
        fps = 24
    if fps not in (24, 25, 30, 60):
        fps = 24

    nle = _nle()
    try:
        if fmt == "jianying":
            result = await asyncio.to_thread(nle.export_jianying_draft, project_id, episode_id)
        elif fmt == "edl":
            result = await asyncio.to_thread(nle.export_cmx3600_edl, project_id, episode_id, fps)
        else:
            result = await asyncio.to_thread(
                nle.export_fcp7_xmeml, project_id, episode_id, fps, export_act, export_scene
            )
    except ValueError as error:
        msg = _common().public_validation_message(error, public="未找到可导出的项目内容。")
        return web.json_response({"ok": False, "error": "export_failed", "message": msg}, status=404)
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="export_failed", public="导出失败，请稍后重试。", status=500
        )
    return web.json_response(result, status=200 if result.get("ok") else 400, headers={"Cache-Control": "no-store"})


PROJECT_PAGE = """<!doctype html>
<html lang="zh-CN" data-waxa-auth-client="1">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="waxa-version" content="__WAXA_VERSION__">
<title>Waxa Studio · 项目视图</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23007AFF' stroke-width='1.6' stroke-linejoin='round'%3E%3Crect x='1.5' y='3' width='13' height='10' rx='1.6'/%3E%3Cpath d='M1.5 6.2h13M5.2 3v10M10.8 3v10'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/waxa/static/waxa_project_v070.css?v=__WAXA_VERSION__">
<script src="/waxa/static/waxa_auth_client_v081.js?v=__WAXA_VERSION__"></script>
</head>
<body>
<div id="waxa-project-root" class="waxa-prj-app"></div>
<script type="module" src="/waxa/static/waxa_project_v070.js?v=__WAXA_VERSION__"></script>
</body>
</html>
"""


async def projects_page(_request: web.Request) -> web.Response:
    return web.Response(
        text=waxa_version.render_page(PROJECT_PAGE),
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-store"},
    )


async def inspirations_list(request: web.Request) -> web.Response:
    try:
        limit = int(request.query.get("limit") or 50)
    except ValueError:
        limit = 50
    items = await asyncio.to_thread(_db().list_inspirations, limit)
    return web.json_response({"inspirations": items}, headers={"Cache-Control": "no-store"})


async def inspirations_create(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    project_id = str(payload.get("project_id") or "").strip()
    intent = str(payload.get("intent") or "").strip()
    if not prompt and not attachments:
        return web.json_response({"error": "prompt_or_attachments_required"}, status=400)
    item = await asyncio.to_thread(_db().create_inspiration, prompt, attachments, project_id, intent)
    return web.json_response({"ok": True, "inspiration": item}, headers={"Cache-Control": "no-store"})


async def inspirations_delete(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    if not iid:
        return web.json_response({"error": "inspiration_id_required"}, status=400)
    resp = _invalid_id(iid, "invalid_inspiration_id")
    if resp:
        return resp
    ok = await asyncio.to_thread(_db().delete_inspiration, iid)
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def inspirations_promote(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    iid = str(payload.get("id") or "").strip()
    pid = str(payload.get("project_id") or "").strip()
    title = str(payload.get("new_project_title") or "").strip()
    if not iid:
        return web.json_response({"error": "inspiration_id_required"}, status=400)
    resp = _invalid_id(iid, "invalid_inspiration_id")
    if resp:
        return resp
    if pid:
        resp = _invalid_id(pid, "invalid_project_id")
        if resp:
            return resp
    try:
        res = await asyncio.to_thread(_db().promote_inspiration_to_project, iid, pid, title)
    except KeyError as error:
        return _keyerror_response(error)
    return web.json_response(res)


async def create_interpret(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    prompt = str(payload.get("prompt") or "").strip()
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), list) else []
    parsed = _db().interpret_creation_intent(prompt, attachments)
    if payload.get("save", False) and (prompt or attachments):
        item = await asyncio.to_thread(
            _db().create_inspiration,
            prompt,
            attachments,
            str(payload.get("project_id") or "").strip(),
            str(payload.get("intent") or "").strip(),
        )
        parsed["inspiration"] = item
    return web.json_response({"ok": True, **parsed}, headers={"Cache-Control": "no-store"})


async def static_asset(request: web.Request) -> web.Response:
    name = request.match_info.get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        return web.json_response({"error": "not_found"}, status=404)
    web_dir = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
    target = os.path.realpath(os.path.join(web_dir, name))
    try:
        inside = os.path.commonpath([web_dir, target]) == web_dir
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(target):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(target, headers={"Cache-Control": "no-store"})


def _tools():
    try:
        from . import studio_tools
    except ImportError:
        import studio_tools  # type: ignore
    return studio_tools


async def tools_list(request: web.Request) -> web.Response:
    cap = (request.query.get("capability") or "").strip()
    include_disabled = (request.query.get("include_disabled") or "1").strip() != "0"
    t = _tools()
    settings = await asyncio.to_thread(t.get_tools_settings)
    workflows = await asyncio.to_thread(
        t.list_tools_workflows,
        capability=cap,
        include_disabled=include_disabled,
    )
    return web.json_response({
        "ok": True,
        "settings": settings,
        "workflows": workflows,
        "capabilities": t.CAPABILITIES,
    })


async def tools_settings_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    settings = await asyncio.to_thread(_tools().save_tools_settings, payload)
    return web.json_response({"ok": True, "settings": settings})


async def tools_scan_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request) or {}
    root_dir = payload.get("workflow_root") if "workflow_root" in payload else None
    res = await asyncio.to_thread(_tools().scan_workflows_directory, root_dir)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def tools_save_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        item = await asyncio.to_thread(_tools().save_tool_entry, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "workflow": item})


async def tools_reorder_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    cap = str(payload.get("capability") or "").strip()
    ids = payload.get("ordered_ids") if isinstance(payload.get("ordered_ids"), list) else []
    ok = await asyncio.to_thread(_tools().reorder_tools, cap, ids)
    return web.json_response({"ok": ok}, status=200 if ok else 400)


async def tools_delete_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    tid = str(payload.get("id") or "").strip()
    ok = await asyncio.to_thread(_tools().delete_tool_entry, tid)
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def tools_cover_get(request: web.Request) -> web.Response:
    tid = (request.query.get("id") or "").strip()
    path = await asyncio.to_thread(_tools().get_tool_cover_path, tid)
    if not path or not os.path.isfile(path):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def tools_lora_cover_get(request: web.Request) -> web.Response:
    lid = (request.query.get("id") or "").strip()
    path = await asyncio.to_thread(_tools().get_lora_cover_path, lid)
    if not path or not os.path.isfile(path):
        return web.json_response({"error": "not_found"}, status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def tools_loras_list(request: web.Request) -> web.Response:
    cat = (request.query.get("category") or "").strip()
    sub = (request.query.get("sub_category") or "").strip()
    base = (request.query.get("base_model") or "").strip()
    t = _tools()
    items = await asyncio.to_thread(
        t.list_tools_loras,
        category=cat,
        sub_category=sub,
        base_model=base,
    )
    settings = await asyncio.to_thread(t.get_tools_settings)
    return web.json_response({
        "ok": True,
        "loras": items,
        "categories": t.LORA_CATEGORIES,
        "lora_root": settings.get("lora_root", ""),
    })


async def tools_loras_scan_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request) or {}
    lora_root = payload.get("lora_root") if "lora_root" in payload else None
    res = await asyncio.to_thread(_tools().scan_loras_directory, lora_root)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def tools_bindings_get(request: web.Request) -> web.Response:
    st = (request.query.get("scope_type") or "global").strip()
    sid = (request.query.get("scope_id") or "").strip()
    bindings = await asyncio.to_thread(_tools().get_scope_bindings, st, sid)
    return web.json_response({"ok": True, "bindings": bindings})


async def tools_bindings_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        saved = await asyncio.to_thread(_tools().save_scope_binding, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "binding": saved})


async def tools_resolve_get(request: web.Request) -> web.Response:
    cap = (request.query.get("capability") or "image_gen").strip()
    pid = (request.query.get("project_id") or "").strip()
    epid = (request.query.get("episode_id") or "").strip()
    raw_sa = (request.query.get("asset_ids") or "").strip()
    sa_ids = [s.strip() for s in raw_sa.split(",") if s.strip()] if raw_sa else []
    res = await asyncio.to_thread(
        _tools().resolve_effective_tools,
        cap,
        project_id=pid,
        episode_id=epid,
        studio_asset_ids=sa_ids,
    )
    return web.json_response(res)


async def asset_recipes_get(request: web.Request) -> web.Response:
    sa_id = (request.query.get("studio_asset_id") or "").strip()
    if not sa_id:
        return web.json_response({"error": "studio_asset_id_required"}, status=400)
    resp = _invalid_id(sa_id, "invalid_studio_asset_id")
    if resp:
        return resp
    items = await asyncio.to_thread(_tools().list_asset_lora_recipes, sa_id)
    auto_items = await asyncio.to_thread(_tools().extract_character_recipes_from_asset, sa_id, save=False)
    saved_bms = {str(r.get("base_model") or "").strip().lower() for r in items}
    auto_unpinned = [r for r in auto_items if str(r.get("base_model") or "").strip().lower() not in saved_bms]
    return web.json_response({"ok": True, "recipes": items, "auto_recipes": auto_unpinned})


async def asset_recipes_post(request: web.Request) -> web.Response:
    payload = await _common().read_json_dict(request)
    if payload is None:
        return web.json_response({"error": "invalid_json"}, status=400)
    action = str(payload.get("action") or "save").lower()
    if action == "delete":
        ok = await asyncio.to_thread(_tools().delete_asset_lora_recipe, str(payload.get("id") or ""))
        return web.json_response({"ok": ok}, status=200 if ok else 404)
    if action == "extract":
        sa_id = str(payload.get("studio_asset_id") or "").strip()
        if not sa_id:
            return web.json_response({"error": "studio_asset_id_required"}, status=400)
        resp = _invalid_id(sa_id, "invalid_studio_asset_id")
        if resp:
            return resp
        saved = await asyncio.to_thread(
            _tools().extract_character_recipes_from_asset,
            sa_id,
            save=True,
            overwrite=bool(payload.get("overwrite", True)),
        )
        all_recipes = await asyncio.to_thread(_tools().list_asset_lora_recipes, sa_id)
        return web.json_response({"ok": True, "extracted": saved, "recipes": all_recipes})
    try:
        item = await asyncio.to_thread(_tools().save_asset_lora_recipe, payload)
    except ValueError as err:
        return web.json_response({"error": str(err)}, status=400)
    return web.json_response({"ok": True, "recipe": item})


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception:  # noqa: BLE001
        return
    instance = getattr(PromptServer, "instance", None)
    routes = getattr(instance, "routes", None) if instance else None
    if routes is None:
        return
    routes.get("/waxa")(projects_page)
    routes.get("/waxa/tools")(projects_page)
    routes.get("/waxa/tools/")(projects_page)
    routes.get("/waxa/tools/list")(tools_list)
    routes.post("/waxa/tools/settings")(tools_settings_post)
    routes.post("/waxa/tools/scan")(tools_scan_post)
    routes.post("/waxa/tools/save")(tools_save_post)
    routes.post("/waxa/tools/reorder")(tools_reorder_post)
    routes.post("/waxa/tools/delete")(tools_delete_post)
    routes.get("/waxa/tools/cover")(tools_cover_get)
    routes.get("/waxa/tools/lora_cover")(tools_lora_cover_get)
    routes.get("/waxa/tools/loras")(tools_loras_list)
    routes.post("/waxa/tools/loras/scan")(tools_loras_scan_post)
    routes.get("/waxa/tools/bindings")(tools_bindings_get)
    routes.post("/waxa/tools/bindings")(tools_bindings_post)
    routes.get("/waxa/tools/resolve")(tools_resolve_get)
    routes.get(f"{ROUTE_PREFIX}/asset_recipes")(asset_recipes_get)
    routes.post(f"{ROUTE_PREFIX}/asset_recipes")(asset_recipes_post)
    routes.get("/waxa/settings")(projects_page)
    routes.get("/waxa/settings/")(projects_page)
    routes.get(ROUTE_PREFIX)(projects_page)
    routes.get(f"{ROUTE_PREFIX}/")(projects_page)
    routes.get("/waxa/inspirations")(inspirations_list)
    routes.get("/waxa/inspirations/")(inspirations_list)
    routes.post("/waxa/inspirations")(inspirations_create)
    routes.post("/waxa/inspirations/delete")(inspirations_delete)
    routes.post("/waxa/inspirations/promote")(inspirations_promote)
    routes.post("/waxa/create/interpret")(create_interpret)
    routes.get(f"{ROUTE_PREFIX}/list")(projects_list)
    routes.get(f"{ROUTE_PREFIX}/choices")(project_choices)
    routes.get(f"{ROUTE_PREFIX}/episode_choices")(episode_choices)
    routes.get(f"{ROUTE_PREFIX}/asset_choices")(studio_asset_choices)
    routes.get(f"{ROUTE_PREFIX}/audio_choices")(studio_audio_choices)
    routes.get(f"{ROUTE_PREFIX}/get")(project_get)
    routes.get(f"{ROUTE_PREFIX}/summary")(project_summary)
    routes.get(f"{ROUTE_PREFIX}/plan")(project_plan)
    import threading
    threading.Thread(target=_tools().startup_auto_scan, daemon=True).start()
    routes.post(f"{ROUTE_PREFIX}/create")(project_create)
    routes.post(f"{ROUTE_PREFIX}/update")(project_update)
    routes.post(f"{ROUTE_PREFIX}/episodes")(project_episodes)
    routes.post(f"{ROUTE_PREFIX}/shots")(project_shots)
    routes.post(f"{ROUTE_PREFIX}/assets")(project_studio_assets)
    routes.post(f"{ROUTE_PREFIX}/upload_studio_asset")(project_upload_studio_asset)
    routes.post(f"{ROUTE_PREFIX}/audio_cues")(project_audio_cues)
    routes.post(f"{ROUTE_PREFIX}/import_script")(project_import_script)
    routes.post(f"{ROUTE_PREFIX}/documents")(project_documents)
    routes.post(f"{ROUTE_PREFIX}/cuts")(project_cuts)
    routes.post(f"{ROUTE_PREFIX}/clips")(project_add_clips)
    routes.post(f"{ROUTE_PREFIX}/sync_dir")(project_sync_dir)
    routes.post(f"{ROUTE_PREFIX}/reconcile")(project_reconcile)
    routes.post(f"{ROUTE_PREFIX}/export")(project_export)
    routes.delete(f"{ROUTE_PREFIX}/delete")(project_delete)
    routes.get("/waxa/static/{name}")(static_asset)
    _ROUTES_REGISTERED = True


register_routes()
