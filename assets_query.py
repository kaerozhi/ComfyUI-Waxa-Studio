"""Read-only asset queries for the Waxa asset browser.

ComfyUI's own ``/api/assets`` cannot sort by rating (it is only a tag) and has
no metadata predicate (``metadata_filter`` is rejected). Rather than bend that
route, this module reads the same SQLite database directly and answers the
questions the native API cannot:

* sort by file time (real generation time), name, size, rating, index time;
* filter by rating, tags, name, source root, metadata presence;
* filter by "has workflow / has prompt" using a sidecar index built once from
  the PNG text chunks (the assets DB does not store them).

The main connection is opened ``mode=ro`` and every query runs in a worker
thread, so a slow scan of ~100k rows never blocks the aiohttp loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from aiohttp import web

try:
    from . import waxa_assets_mv
except ImportError:  # standalone top-level import
    import waxa_assets_mv  # type: ignore

try:
    from . import waxa_asset_batch
except ImportError:  # standalone top-level import
    import waxa_asset_batch  # type: ignore

try:
    from . import waxa_version
except ImportError:  # standalone top-level import
    import waxa_version  # type: ignore


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


_ROUTES_REGISTERED = False

#: Sidecar database, next to ComfyUI's own DB in the user directory.
INDEX_FILENAME = "waxa_asset_flags.db"

_INDEX_LOCK = threading.Lock()
_INDEX_STATE: dict[str, Any] = {
    "state": "idle",  # idle | running | done | error
    "scanned": 0,
    "total": 0,
    "has_workflow": 0,
    "has_prompt": 0,
    "error": None,
    "started_at": None,
    "finished_at": None,
}

#: Cache for the "same file, several asset rows" cleanup. Detecting it costs a
#: couple of hundred milliseconds over ~100k rows, so it is recomputed at most
#: once per TTL instead of on every page.
_DUPE_LOCK = threading.Lock()
_DUPE_CACHE: dict[str, Any] = {"at": 0.0, "ids": [], "groups": [], "db": ""}
_DUPE_TTL = 45.0
_DUPE_MAX = 4000
_DUPE_TABLE = "waxa_dupe_ids"


# --------------------------------------------------------------------------- helpers


def _readonly_uri(db_path: str) -> str:
    """Build a SQLite read-only URI that works with Windows drive letters."""

    try:
        from .waxa_sqlite import sqlite_readonly_uri
    except ImportError:  # standalone top-level import
        from waxa_sqlite import sqlite_readonly_uri  # type: ignore

    return sqlite_readonly_uri(db_path)


def _assets_db_path() -> str:
    override = os.environ.get("WAXA_ASSETS_DB")
    if override:
        return os.path.abspath(override)
    if os.environ.get("WAXA_USER_DIR"):
        candidate = os.path.join(os.path.abspath(os.environ["WAXA_USER_DIR"]), "comfyui.db")
        if os.path.exists(candidate):
            return candidate
    from app.database.db import get_db_path

    return get_db_path()


def _user_directory() -> str:
    if os.environ.get("WAXA_USER_DIR"):
        return os.path.abspath(os.environ["WAXA_USER_DIR"])
    try:
        import folder_paths

        return folder_paths.get_user_directory()
    except Exception:  # noqa: BLE001
        try:
            from . import waxa_common  # type: ignore
        except ImportError:
            import waxa_common  # type: ignore
        return waxa_common.user_dir()


def _index_path() -> str:
    return os.path.join(_user_directory(), INDEX_FILENAME)


def _index_ready() -> bool:
    path = _index_path()
    if not os.path.exists(path):
        return False
    try:
        con = sqlite3.connect(path, timeout=5)
        try:
            row = con.execute(
                "select count(*) from sqlite_master where type='table' and name='flags'"
            ).fetchone()
            return bool(row and row[0])
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _root_prefixes() -> dict[str, str]:
    """Absolute prefixes for the three media roots, each with a trailing separator."""
    def norm(value: str | None) -> str:
        if not value:
            return ""
        value = os.path.abspath(value)
        return value if value.endswith(os.sep) else value + os.sep

    if os.environ.get("WAXA_OUTPUT_DIR"):
        return {
            "output": norm(os.environ["WAXA_OUTPUT_DIR"]),
            "input": norm(os.environ.get("WAXA_INPUT_DIR")),
            "temp": "",
        }

    import folder_paths

    return {
        "output": norm(folder_paths.get_output_directory()),
        "input": norm(folder_paths.get_input_directory()),
        "temp": norm(folder_paths.get_temp_directory()),
    }


def _upper_bound(prefix: str) -> str:
    """Smallest string greater than every string starting with ``prefix``."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _prefix_variants(prefix: str) -> list[str]:
    """Return the prefix in both Windows and POSIX separator shapes.

    ComfyUI normally stores native paths, but manually imported assets or a
    restored database may use forward slashes or different drive-letter case.
    """
    if not prefix:
        return []
    bases = {prefix}
    if os.sep == "\\" and len(prefix) >= 2 and prefix[1] == ":":
        bases.add(prefix[0].lower() + prefix[1:])
        bases.add(prefix[0].upper() + prefix[1:])
    variants = set(bases)
    for item in bases:
        if os.sep == "\\":
            variants.add(item.replace("\\", "/"))
        else:
            variants.add(item.replace("/", "\\"))
    return sorted(variants)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _relative_folder(value: str | None) -> str:
    """Normalise a folder path to ``a/b/c`` with no leading slash or ``..``.

    ``..`` is resolved against the stack (``a/../b`` -> ``b``); a leading
    ``..`` that would escape the root is dropped rather than allowed through.
    """
    text = (value or "").replace("\\", "/").strip()
    stack: list[str] = []
    for part in text.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            if stack:
                stack.pop()
            continue
        stack.append(part)
    return "/".join(stack)


# --------------------------------------------------------------------------- query


SORTS = {
    "generated": "(ac.mtime_ns is null), ac.mtime_ns",
    "created": "a.created_at",
    "name": "a.name collate nocase",
    "size": "(ac.size_bytes is null), ac.size_bytes",
    "rating": "(json_extract(a.user_metadata, '$.waxa_rating') is null), "
    "json_extract(a.user_metadata, '$.waxa_rating')",
}

EXTENSION_GROUPS = {
    "image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"),
    "video": (".mp4", ".webm", ".mov", ".mkv"),
    "audio": (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"),
}
MEDIA_EXTENSIONS = tuple(
    extension
    for group in EXTENSION_GROUPS.values()
    for extension in group
)

SORTS_MV = {
    "generated": "(mv.mtime_ns is null), mv.mtime_ns",
    "created": "mv.created_at",
    "name": "mv.name_lower",
    "size": "(mv.size_bytes is null), mv.size_bytes",
    "rating": "(mv.rating is null), mv.rating",
}


def _mv_roots() -> dict[str, str]:
    return {name: prefix for name, prefix in _root_prefixes().items() if prefix}


def _mv_prefixes() -> dict[str, str]:
    out: dict[str, str] = {}
    for name, prefix in _mv_roots().items():
        key = prefix.replace("\\", "/").lower().rstrip("/")
        if key:
            out[name] = key + "/"
    return out


def _mv_usable() -> bool:
    """True when the materialized projection matches the live asset DB."""
    if os.environ.get("WAXA_DISABLE_ASSET_MV") == "1":
        return False
    try:
        source = _assets_db_path()
        index = _index_path()
    except Exception:  # noqa: BLE001
        return False
    if not source or not os.path.isfile(source) or not os.path.isfile(index):
        return False
    try:
        if waxa_assets_mv.is_current(source, index):
            return True
        waxa_assets_mv.start_background(
            source, index, _mv_roots(), EXTENSION_GROUPS
        )
    except Exception:  # noqa: BLE001 - any failure keeps the canonical path
        pass
    return False


def _build_mv_where(query: dict[str, str]) -> tuple[list[str], list[Any]]:
    """Equivalent of :func:`_build_where` over the materialized projection."""
    where: list[str] = ["mv.is_missing = 0"]
    params: list[Any] = []
    source = (query.get("source") or "media").lower()
    media_type = (query.get("media_type") or "all").lower()
    if media_type not in EXTENSION_GROUPS:
        media_type = "all"
    skip_media_filter = source == "all" and media_type == "all"
    if not skip_media_filter:
        if media_type in EXTENSION_GROUPS:
            where.append("mv.kind = ?")
            params.append(media_type)
        else:
            where.append("mv.kind in ('image', 'video', 'audio')")

    prefixes = _mv_prefixes()
    if source in prefixes:
        where.append("mv.source = ?")
        params.append(source)
    elif source != "all":
        chosen = ["output"] if _output_only() else ["output", "input", "temp"]
        chosen = [name for name in chosen if name in prefixes]
        if chosen:
            where.append(
                "mv.source in (" + ",".join("?" * len(chosen)) + ")"
            )
            params.extend(chosen)

    for folder in _hidden_folders():
        key = "/" + str(folder).replace("\\", "/").strip("/").lower() + "/"
        if key != "//":
            where.append("instr(mv.path_key, ?) = 0")
            params.append(key)

    rating = (query.get("rating") or "all").lower()
    if rating == "none":
        where.append("mv.rating is null")
    elif rating in {"1", "2", "3", "4", "5"}:
        where.append("mv.rating = ?")
        params.append(int(rating))

    for tag in _csv(query.get("tags")):
        if tag.startswith("waxa:rating:"):
            continue
        where.append("instr(mv.tags_keys, ?) > 0")
        params.append(f"\x1f{tag}\x1f")

    version = (query.get("version") or "all").lower()
    if version == "main":
        where.append(
            "(mv.version_set = '' or mv.version_main is null or mv.version_main != 0)"
        )
    elif version and version not in {"all", "any"}:
        where.append("mv.version_set = ?")
        params.append(version)

    text = (query.get("q") or "").strip()
    if text:
        field = (query.get("search_field") or "").lower()

        def term_clause(token: str) -> tuple[str, list[str]]:
            pat = f"%{_escape_like(token.lower())}%"
            if field == "tag":
                return (
                    "lower(mv.tags_keys) like ? escape '\\'",
                    [pat],
                )
            if field == "name":
                return ("mv.name_lower like ? escape '\\'", [pat])
            return (
                "(mv.name_lower like ? escape '\\' "
                "or mv.title_lower like ? escape '\\' "
                "or mv.description_lower like ? escape '\\' "
                "or mv.tags_lower like ? escape '\\')",
                [pat, pat, pat, pat],
            )

        or_groups = [
            group.strip()
            for group in re.split(r"\s+(?:OR|or)\s+", text)
            if group.strip()
        ]
        group_sqls: list[str] = []
        group_params: list[str] = []
        for group in or_groups:
            tokens = [tok for tok in re.split(r"[\s,，+]+", group) if tok]
            and_sqls: list[str] = []
            for token in tokens:
                negate = False
                if len(token) > 1 and token[0] in ("-", "!"):
                    negate = True
                    token = token[1:]
                alts = [alt for alt in token.split("|") if alt]
                if not alts:
                    continue
                if len(alts) == 1:
                    clause, clause_params = term_clause(alts[0])
                else:
                    parts: list[str] = []
                    clause_params = []
                    for alt in alts:
                        part, part_params = term_clause(alt)
                        parts.append(part)
                        clause_params.extend(part_params)
                    clause = "(" + " or ".join(parts) + ")"
                if negate:
                    clause = f"not ({clause})"
                and_sqls.append(clause)
                group_params.extend(clause_params)
            if and_sqls:
                group_sqls.append("(" + " and ".join(and_sqls) + ")")
        if group_sqls:
            where.append("(" + " or ".join(group_sqls) + ")")
            params.extend(group_params)

    after = _day_bounds_ns(query.get("after"), end=False)
    if after is not None:
        where.append("mv.mtime_ns >= ?")
        params.append(after)
    before = _day_bounds_ns(query.get("before"), end=True)
    if before is not None:
        where.append("mv.mtime_ns <= ?")
        params.append(before)
    if query.get("has_meta") in {"1", "true"}:
        where.append("mv.has_meta = 1")

    folder = _relative_folder(query.get("folder"))
    if folder and source in prefixes:
        base = prefixes[source]
        target = base + folder.lower().replace("\\", "/").strip("/") + "/"
        where.append("(mv.path_key >= ? and mv.path_key < ?)")
        params.extend([target, _upper_bound(target)])
        if (query.get("folder_recursive") or "1").lower() not in {"1", "true"}:
            where.append("instr(substr(mv.path_key, ?), '/') = 0")
            params.append(len(target) + 1)
    return where, params


def _day_bounds_ns(value: str | None, *, end: bool) -> int | None:
    """Convert a YYYY-MM-DD local date into an epoch-nanosecond bound."""
    if not value:
        return None
    try:
        from datetime import date, datetime, time

        parsed = date.fromisoformat(value.strip())
    except (TypeError, ValueError):
        return None
    moment = time(23, 59, 59, 999999) if end else time(0, 0, 0)
    return int(datetime.combine(parsed, moment).timestamp() * 1_000_000_000)


def _output_only() -> bool:
    try:
        try:
            from .publish_targets import output_only
        except ImportError:
            from publish_targets import output_only

        return bool(output_only())
    except Exception:  # noqa: BLE001
        return False


def _hidden_folders() -> list[str]:
    """Folders the user chose to keep out of the browser (Lora previews, etc.).

    Stored with the publish settings; read lazily so a broken settings file can
    never take the whole browser down.
    """
    try:
        try:
            from .publish_targets import hidden_folders
        except ImportError:
            from publish_targets import hidden_folders

        return [str(folder) for folder in hidden_folders() if str(folder).strip()]
    except Exception:  # noqa: BLE001 - settings are optional
        return []


def _hidden_clauses() -> tuple[list[str], list[Any]]:
    """SQL that drops rows living inside a hidden folder."""
    clauses: list[str] = []
    params: list[Any] = []
    for folder in _hidden_folders():
        folder = folder.replace("\\", "/").strip("/")
        if not folder:
            continue
        # Both separator shapes: the DB holds native Windows paths, while the
        # setting itself is always written with slashes.
        windows = _escape_like(folder.replace("/", "\\"))
        posix = _escape_like(folder)
        clauses.append("(ac.path not like ? escape '\\' and ac.path not like ? escape '\\')")
        params.extend([f"%\\\\{windows}\\\\%", f"%/{posix}/%"])
    return clauses, params


def _has_user_meta(raw: Any) -> bool:
    text = (raw or "").strip() if isinstance(raw, str) else ""
    return bool(text) and text not in {"{}", "null"}


_DUPE_CALC_LOCK = threading.Lock()


def _duplicate_groups() -> list[dict[str, Any]]:
    """One entry per repeated file: the record to keep and the ones to hide.

    ComfyUI indexes a file as a *content* row and puts no uniqueness on the
    path, so a file indexed twice keeps two contents — and two assets — aimed
    at one path. The grid then shows the same picture twice. Video walks into
    this most often: it is written, closed and then finished by ffmpeg, so the
    indexer can run twice on the same file within a few milliseconds.

    One record wins (the one already carrying the user's rating/title, else the
    oldest) and the rest are hidden from every list and count here. Hiding is
    not deleting: those rows stay readable for ComfyUI itself until the user
    runs the merge in Settings.
    """
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return []
    now = time.time()
    with _DUPE_LOCK:
        cached = dict(_DUPE_CACHE)
    if cached["db"] == db_path and now - cached["at"] < _DUPE_TTL:
        return cached["groups"]

    with _DUPE_CALC_LOCK:
        now = time.time()
        with _DUPE_LOCK:
            cached = dict(_DUPE_CACHE)
        if cached["db"] == db_path and now - cached["at"] < _DUPE_TTL:
            return cached["groups"]
        return _compute_duplicate_groups(db_path, cached)


def _compute_duplicate_groups(db_path: str, cached: dict[str, Any]) -> list[dict[str, Any]]:

    groups: list[dict[str, Any]] = []
    try:
        con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
        try:
            # Two shapes of the same problem: one path with several contents,
            # and one content registered by several assets.
            paths = {
                row[0]
                for row in con.execute(
                    "select lower(path) from asset_contents "
                    "group by lower(path) having count(*) > 1"
                )
                if row[0]
            }
            paths.update(
                row[0]
                for row in con.execute(
                    "select distinct lower(ac.path) from assets a "
                    "join asset_contents ac on ac.id = a.content_id "
                    "where a.content_id in (select content_id from assets "
                    "group by content_id having count(*) > 1)"
                )
                if row[0]
            )
            if paths:
                rows = []
                path_list = list(paths)
                for offset in range(0, len(path_list), 500):
                    chunk = path_list[offset : offset + 500]
                    rows.extend(
                        con.execute(
                            "select a.id, ac.path, a.created_at, a.user_metadata, coalesce(ac.is_missing, 0) "
                            "from assets a join asset_contents ac on ac.id = a.content_id "
                            f"where lower(ac.path) in ({','.join('?' * len(chunk))})",
                            chunk,
                        ).fetchall()
                    )
                by_path: dict[str, list[tuple[Any, ...]]] = {}
                for row in rows:
                    by_path.setdefault((row[1] or "").lower(), []).append(row)
                budget = _DUPE_MAX
                for key, entries in by_path.items():
                    if len(entries) < 2:
                        continue
                    entries.sort(
                        key=lambda item: (
                            1 if item[4] else 0,
                            0 if _has_user_meta(item[3]) else 1,
                            item[2] or "",
                            item[0],
                        )
                    )
                    losers = [entry[0] for entry in entries[1:] if budget > 0]
                    if not losers:
                        continue
                    budget -= len(losers)
                    groups.append(
                        {
                            "path": entries[0][1],
                            "keeper": entries[0][0],
                            "losers": losers,
                        }
                    )
        finally:
            con.close()
    except sqlite3.Error:
        return cached["groups"] if cached["db"] == db_path else []

    with _DUPE_LOCK:
        _DUPE_CACHE.update({"at": time.time(), "groups": groups, "db": db_path, "ids": []})
    return groups


def _duplicate_asset_ids() -> list[str]:
    """The hidden half of every duplicate group, as one flat list."""
    ids = [asset_id for group in _duplicate_groups() for asset_id in group["losers"]]
    with _DUPE_LOCK:
        _DUPE_CACHE["ids"] = ids
    return ids


def _prepare_dupes(con: sqlite3.Connection) -> bool:
    """Put the hidden duplicates into a temp table on this connection.

    They cannot travel as ``id not in (?,?,…)``: with a few hundred bind
    parameters SQLite compares the list linearly for every candidate row and a
    page that took 50 ms took a full second. As a keyed temp table the check is
    an index lookup per row again. Temp tables live in their own database, so
    this works on the read-only connection too.
    """
    ids = _duplicate_asset_ids()
    if not ids:
        return False
    try:
        con.execute(
            f"create temp table if not exists {_DUPE_TABLE} (id text primary key)"
        )
        con.executemany(
            f"insert or ignore into {_DUPE_TABLE} (id) values (?)",
            [(asset_id,) for asset_id in ids],
        )
    except sqlite3.Error:
        # A list is not worth a broken page; the grid then shows the duplicates.
        return False
    return True


def _dupe_clause(column: str) -> str:
    """SQL dropping the hidden duplicates of a repeated file."""
    return f"not exists (select 1 from temp.{_DUPE_TABLE} d where d.id = {column})"


def _reset_dupe_cache() -> None:
    """Forget the duplicate set after rows were removed or files moved."""
    with _DUPE_LOCK:
        _DUPE_CACHE.update({"at": 0.0, "ids": [], "groups": [], "db": ""})


def _merge_meta(keeper: dict[str, Any], loser: dict[str, Any]) -> dict[str, Any]:
    """Fold a loser's metadata into the keeper's without losing either side.

    The keeper's own values win; a rating only fills in when the keeper has
    none, and then the highest one wins, because the row that survived was
    picked for having metadata in the first place.
    """
    merged = dict(keeper)
    for key, value in (loser or {}).items():
        current = merged.get(key)
        if current in (None, "", 0, {}):
            merged[key] = value
        elif isinstance(current, (int, float)) and isinstance(value, (int, float)):
            merged[key] = max(current, value)
    return merged


def _merge_duplicate_records() -> dict[str, Any]:
    """Delete the hidden duplicate rows, folding their tags and metadata in first.

    Hiding is what the grid does on its own; this is the cleanup the user asks
    for once they trust it, and the only thing that also clears ComfyUI's own
    asset panel. Rows go through ComfyUI's own write session so a concurrent
    registration cannot interleave, and content rows left pointing at nothing
    are retired with ``is_missing`` rather than deleted — a path keeps its
    history, and the live-path unique index stops carrying the same file twice.
    """
    groups = _duplicate_groups()
    if not groups:
        return {"groups": 0, "removed": 0, "contents_retired": 0, "skipped": 0}
    try:
        from sqlalchemy import false, func, select

        from app.assets.database.models import Asset, AssetContent, AssetTag
        from app.database.db import create_write_session
    except Exception as error:  # noqa: BLE001 - older ComfyUI without the asset system
        _common().log_exception("assets_unavailable", error)
        return {"error": "assets_unavailable", "message": "当前 ComfyUI 版本不支持该资产操作。"}

    removed = retired = skipped = 0
    try:
        with create_write_session() as session:
            for group in groups:
                keeper = session.get(Asset, group["keeper"])
                if keeper is None:
                    continue
                merged = dict(keeper.user_metadata or {})
                keeper_tags = {
                    row[0]
                    for row in session.execute(
                        select(AssetTag.tag_name).where(
                            AssetTag.asset_id == group["keeper"]
                        )
                    )
                }
                for loser_id in group["losers"]:
                    loser = session.get(Asset, loser_id)
                    if loser is None:
                        continue
                    if session.scalar(
                        select(Asset.id).where(Asset.preview_id == loser_id).limit(1)
                    ) is not None:
                        # Another record shows this one as its preview; leave it
                        # alone rather than blank that preview.
                        skipped += 1
                        continue
                    merged = _merge_meta(merged, loser.user_metadata or {})
                    for tag_name, origin in session.execute(
                        select(AssetTag.tag_name, AssetTag.origin).where(
                            AssetTag.asset_id == loser_id
                        )
                    ):
                        if tag_name in keeper_tags:
                            continue
                        keeper_tags.add(tag_name)
                        session.execute(
                            AssetTag.__table__.insert().values(
                                asset_id=group["keeper"],
                                tag_name=tag_name,
                                origin=origin,
                            )
                        )
                    session.delete(loser)
                    removed += 1
                keeper.user_metadata = merged or None
            session.flush()

            # A content row nobody points at any more is the leftover of the
            # second write of the same file; retire it so the path is free.
            for path in {group["path"] for group in groups if group["path"]}:
                for content in session.scalars(
                    select(AssetContent).where(
                        func.lower(AssetContent.path) == path.lower(),
                        AssetContent.is_missing == false(),
                    )
                ).all():
                    if session.scalar(
                        select(Asset.id).where(Asset.content_id == content.id).limit(1)
                    ) is None:
                        content.is_missing = True
                        retired += 1
            session.commit()
    except Exception as error:  # noqa: BLE001 - report, never 500 the caller
        _reset_dupe_cache()
        _common().log_exception("merge_dupes", error)
        return {"error": "merge_failed", "message": "合并失败，请稍后重试。"}

    _reset_dupe_cache()
    return {
        "groups": len(groups),
        "removed": removed,
        "contents_retired": retired,
        "skipped": skipped,
    }


def _duplicates_report() -> dict[str, Any]:
    groups = _duplicate_groups()
    return {
        "groups": len(groups),
        "records": sum(len(group["losers"]) for group in groups),
    }


# ------------------------------------------------------------------- batch runs
#
# ComfyUI stamps every asset with the id of the job that produced it, and one
# execution — one click of Run — is one job no matter how many images came out of
# it. That is exactly the question "which of these are takes of the same idea",
# and it costs one column instead of guessing from timestamps or filenames.
#
# The number in the filename is a node-wide counter, not a batch position, so the
# prefix beside it is what separates two SaveImage nodes of the same job: a
# workflow that writes a preview and a full-size render should not end up as
# versions of each other.

BATCH_SUFFIX_RE = re.compile(r"^(?P<prefix>.*?)_\d+_(?P<ext>\.[A-Za-z0-9]+)$")


def _batch_prefix(name: str) -> str:
    base = os.path.basename(str(name or ""))
    match = BATCH_SUFFIX_RE.match(base)
    return match.group("prefix") if match else base


def _batch_key(job_id: str, name: str) -> str:
    """Stable id for the set a job/prefix pair should become.

    Deterministic on purpose: running the sweep twice must not invent a second
    set for the same run, and a re-run that is grouped late lands on the same
    label as one grouped immediately.
    """
    digest = hashlib.sha1(f"{job_id}|{_batch_prefix(name)}".encode("utf-8")).hexdigest()
    return f"vs-b{digest[:8]}"


def _group_batches(rows, min_size: int = 2) -> list[dict[str, Any]]:
    """Group asset rows by (job, filename prefix), newest job first.

    Rows are anything ``row["column"]`` works on, which keeps this testable
    without a database.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        mime = str(row["mime_type"] or "")
        kind = mime.split("/", 1)[0] if "/" in mime else ""
        if kind not in {"image", "video", "audio"}:
            continue
        try:
            metadata = json.loads(row["user_metadata"] or "{}") or {}
        except (TypeError, ValueError):
            metadata = {}
        key = (str(row["job_id"]), _batch_prefix(row["name"]))
        grouped.setdefault(key, []).append(
            {
                "id": row["id"],
                "name": row["name"],
                "created_at": row["created_at"],
                "kind": kind,
                "size": row["size_bytes"],
                "version": _version_info(metadata),
            }
        )

    groups = []
    for (job_id, prefix), items in grouped.items():
        if len(items) < max(2, min_size):
            continue
        items.sort(key=lambda item: str(item["created_at"] or ""))
        groups.append(
            {
                "job": job_id,
                "prefix": prefix,
                "kind": items[0]["kind"],
                "suggest": _batch_key(job_id, items[0]["name"]),
                "items": items,
                # Only a group nobody has labelled yet is safe to label: mixing
                # into an existing set is the user's decision, not a sweep's.
                "open": all(item["version"] is None for item in items),
            }
        )
    groups.sort(key=lambda group: str(group["items"][0]["created_at"] or ""), reverse=True)
    return groups


def _batches_sync(min_size: int = 2, since: str | None = None, limit: int = 4000) -> dict[str, Any]:
    """Assets that came out of the same job, grouped, newest job first."""
    min_size = max(2, min(50, int(min_size or 2)))
    limit = max(50, min(20000, int(limit or 4000)))
    db_path = _assets_db_path()
    clauses = ["a.job_id is not null", "ac.is_missing = 0"]
    params: list[Any] = []
    if since:
        clauses.append("a.created_at >= ?")
        params.append(since)
    sql = (
        "select a.id, a.name, a.created_at, a.job_id, a.mime_type, a.user_metadata, "
        "ac.size_bytes, ac.path "
        "from assets a join asset_contents ac on ac.id = a.content_id "
        f"where {' and '.join(clauses)} "
        "order by a.created_at desc limit ?"
    )
    params.append(limit)
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()

    groups = _group_batches(rows, min_size)
    return {
        "groups": groups,
        "groups_count": len(groups),
        "assets": sum(len(group["items"]) for group in groups),
        "open_groups": sum(1 for group in groups if group["open"]),
    }


async def asset_batches(request: web.Request) -> web.Response:
    query = request.query
    try:
        min_size = int(query.get("min") or 2)
        limit = int(query.get("limit") or 4000)
    except ValueError:
        return web.json_response({"error": "invalid_query"}, status=400)
    try:
        report = await asyncio.to_thread(
            _batches_sync,
            min_size=min_size,
            since=query.get("since") or None,
            limit=limit,
        )
    except sqlite3.Error as error:
        return _common().internal_error_response(
            error, code="read_failed", public="批次信息读取失败，请稍后重试。", status=500
        )
    return web.json_response(report, headers={"Cache-Control": "no-store"})



def _build_where(query: dict[str, str]) -> tuple[list[str], list[Any]]:
    where: list[str] = ["ac.is_missing = 0"]
    params: list[Any] = []

    source = (query.get("source") or "media").lower()
    media_type = (query.get("media_type") or "all").lower()
    if media_type not in EXTENSION_GROUPS:
        media_type = "all"

    # "all" source without a media type means everything, models included.
    skip_media_filter = source == "all" and media_type == "all"
    if not skip_media_filter:
        extensions = (
            EXTENSION_GROUPS[media_type]
            if media_type in EXTENSION_GROUPS
            else MEDIA_EXTENSIONS
        )
        clauses = " or ".join(["ac.path like ?" for _ in extensions])
        where.append(f"({clauses})")
        params.extend(f"%{ext}" for ext in extensions)

    prefixes = _root_prefixes()
    if source in prefixes:
        chosen = [prefixes[source]]
    elif source == "all":
        chosen = []
    else:  # media: everything except model files (or only output when output_only is enabled)
        chosen = (
            [prefixes["output"]]
            if _output_only()
            else [prefixes[name] for name in ("output", "input", "temp")]
        )
    if chosen:
        clauses = []
        for prefix in chosen:
            for variant in _prefix_variants(prefix):
                clauses.append("(ac.path >= ? and ac.path < ?)")
                params.extend([variant, _upper_bound(variant)])
        if clauses:
            where.append("(" + " or ".join(clauses) + ")")

    hidden_clauses, hidden_params = _hidden_clauses()
    where.extend(hidden_clauses)
    params.extend(hidden_params)

    rating = (query.get("rating") or "all").lower()
    rating_expr = "json_extract(a.user_metadata, '$.waxa_rating')"
    if rating == "none":
        where.append(f"{rating_expr} is null")
    elif rating in {"1", "2", "3", "4", "5"}:
        where.append(f"{rating_expr} = ?")
        params.append(int(rating))

    for tag in _csv(query.get("tags")):
        if tag.startswith("waxa:rating:"):
            continue
        where.append(
            "exists (select 1 from asset_tags xt where xt.asset_id = a.id and xt.tag_name = ?)"
        )
        params.append(tag)

    # A version set is one file at different points in time. Showing every
    # member by default turns one idea into five almost identical tiles, so the
    # grid asks for the main one unless the user is explicitly comparing.
    version = (query.get("version") or "all").lower()
    if version == "main":
        where.append(
            "(not json_valid(a.user_metadata) "
            "or json_extract(a.user_metadata, '$.waxa_version.main') is null "
            "or json_extract(a.user_metadata, '$.waxa_version.main') != 0)"
        )
    elif version and version not in {"all", "any"}:
        where.append("json_extract(a.user_metadata, '$.waxa_version.set') = ?")
        params.append(version)

    text = (query.get("q") or "").strip()
    if text:
        field = (query.get("search_field") or "").lower()

        def _term_clause(tok: str) -> tuple[str, list[str]]:
            pat = f"%{_escape_like(tok)}%"
            if field == "tag":
                return (
                    "exists (select 1 from asset_tags st "
                    "where st.asset_id = a.id and st.tag_name like ? escape '\\')",
                    [pat],
                )
            if field == "name":
                return ("a.name like ? escape '\\'", [pat])
            return (
                "("
                "a.name like ? escape '\\' "
                "or coalesce(case when json_valid(a.user_metadata) "
                "then json_extract(a.user_metadata, '$.waxa_title') end, '') "
                "like ? escape '\\' "
                "or coalesce(case when json_valid(a.user_metadata) "
                "then json_extract(a.user_metadata, '$.waxa_description') end, '') "
                "like ? escape '\\' "
                "or exists (select 1 from asset_tags st "
                "where st.asset_id = a.id and st.tag_name like ? escape '\\' "
                "and lower(st.tag_name) not in "
                "('input', 'output', 'temp', 'models', 'missing', 'preview') "
                "and st.tag_name not like 'waxa:%')"
                ")",
                [pat, pat, pat, pat],
            )

        or_groups = [g.strip() for g in re.split(r"\s+(?:OR|or)\s+", text) if g.strip()]
        group_sqls: list[str] = []
        group_params: list[str] = []
        for grp in or_groups:
            tokens = [tok for tok in re.split(r"[\s,，+]+", grp) if tok]
            and_sqls: list[str] = []
            for tok in tokens:
                negate = False
                if len(tok) > 1 and tok[0] in ("-", "!"):
                    negate = True
                    tok = tok[1:]
                alts = [a for a in tok.split("|") if a]
                if not alts:
                    continue
                if len(alts) == 1:
                    c_sql, c_params = _term_clause(alts[0])
                else:
                    sub_sqls: list[str] = []
                    c_params = []
                    for alt in alts:
                        s_sql, s_params = _term_clause(alt)
                        sub_sqls.append(s_sql)
                        c_params.extend(s_params)
                    c_sql = "(" + " or ".join(sub_sqls) + ")"
                if negate:
                    c_sql = f"not ({c_sql})"
                and_sqls.append(c_sql)
                group_params.extend(c_params)
            if and_sqls:
                group_sqls.append("(" + " and ".join(and_sqls) + ")")
        if group_sqls:
            where.append("(" + " or ".join(group_sqls) + ")")
            params.extend(group_params)

    after = _day_bounds_ns(query.get("after"), end=False)
    if after is not None:
        where.append("ac.mtime_ns >= ?")
        params.append(after)
    before = _day_bounds_ns(query.get("before"), end=True)
    if before is not None:
        where.append("ac.mtime_ns <= ?")
        params.append(before)

    if query.get("has_meta") in {"1", "true"}:
        where.append("a.system_metadata is not null")

    folder = _relative_folder(query.get("folder"))
    if folder and source in prefixes:
        base = prefixes[source]
        target = os.path.normpath(os.path.join(base, *folder.split("/")))
        try:
            inside = os.path.commonpath([base, target]) == os.path.normpath(base)
        except ValueError:
            inside = False
        if inside:
            # Match both separator shapes; the two variants have equal length,
            # so the non-recursive substr offset stays valid for either.
            variants = _prefix_variants(target + os.sep)
            range_clauses = []
            for prefix in variants:
                range_clauses.append("(ac.path >= ? and ac.path < ?)")
                params.extend([prefix, _upper_bound(prefix)])
            where.append("(" + " or ".join(range_clauses) + ")")
            if (query.get("folder_recursive") or "1").lower() not in {"1", "true"}:
                # Only this folder: after the prefix there must be no separator.
                after_prefix = len(variants[0]) + 1
                where.append(
                    "(instr(substr(ac.path, ?), char(92)) = 0 "
                    "and instr(substr(ac.path, ?), '/') = 0)"
                )
                params.extend([after_prefix, after_prefix])

    return where, params


def _tags_sync(limit: int) -> dict[str, Any]:
    """Aggregate tag names for the filter autocomplete.

    Rating tags (``waxa:rating:N``) are excluded because the rating dropdown
    already covers them.
    """
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {"tags": []}
    con = sqlite3.connect(
        _readonly_uri(db_path), uri=True, timeout=15, check_same_thread=False
    )
    try:
        dupe_sql = (
            " and " + _dupe_clause("asset_id") if _prepare_dupes(con) else ""
        )
        rows = con.execute(
            f"""
            select tag_name, count(*) as n
              from asset_tags
             where tag_name is not null
               and tag_name <> ''
               and tag_name not like 'waxa:rating:%'{dupe_sql}
             group by tag_name
             order by n desc, tag_name collate nocase
             limit ?
            """,
            (limit,),
        ).fetchall()
    finally:
        con.close()
    return {"tags": [{"name": row[0], "count": row[1]} for row in rows]}


def _stats_sync() -> dict[str, int]:
    """Library-wide counts, split the way the header sentence reads them.

    Deliberately unfiltered: this line describes the library, not the current
    query. Only the three media groups are counted, which is exactly what the
    default browser view shows (models live in a different source).
    """
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        raise RuntimeError("asset database not found")

    if _mv_usable():
        con = sqlite3.connect(
            _readonly_uri(db_path), uri=True, timeout=15, check_same_thread=False
        )
        try:
            con.execute(
                "attach database ? as waxa", (_readonly_uri(_index_path()),)
            )
            where = ["mv.is_missing = 0", "mv.kind in ('image', 'video', 'audio')"]
            params: list[Any] = []
            for folder in _hidden_folders():
                key = "/" + str(folder).replace("\\", "/").strip("/").lower() + "/"
                if key != "//":
                    where.append("instr(mv.path_key, ?) = 0")
                    params.append(key)
            if _prepare_dupes(con):
                where.append(
                    "not exists (select 1 from temp."
                    f"{_DUPE_TABLE} d where d.id = mv.asset_id)"
                )
            counts = {group: 0 for group in EXTENSION_GROUPS}
            for kind, count in con.execute(
                "select mv.kind, count(*) from waxa.waxa_asset_mv mv "
                f"where {' and '.join(where)} group by mv.kind",
                params,
            ):
                if kind in counts:
                    counts[str(kind)] = int(count or 0)
            counts["total"] = counts["image"] + counts["video"] + counts["audio"]
            return counts
        finally:
            con.close()

    con = sqlite3.connect(
        _readonly_uri(db_path), uri=True, timeout=15, check_same_thread=False
    )
    try:
        counts: dict[str, int] = {}
        hidden_clauses, hidden_params = _hidden_clauses()
        extra = "".join(f" and {clause}" for clause in hidden_clauses)
        if _prepare_dupes(con):
            extra += f" and {_dupe_clause('a.id')}"
        for group, extensions in EXTENSION_GROUPS.items():
            clauses = " or ".join(["lower(ac.path) like ?" for _ in extensions])
            counts[group] = con.execute(
                "select count(*) from assets a "
                "join asset_contents ac on ac.id = a.content_id "
                f"where ac.is_missing = 0 and ({clauses}){extra}",
                [f"%{extension}" for extension in extensions] + hidden_params,
            ).fetchone()[0]
    finally:
        con.close()

    counts["total"] = counts["image"] + counts["video"] + counts["audio"]
    return counts


def _match_resource(resources_text: Any, want_name: str, want_type: str) -> int:
    """Match ``want_name`` within a newline-delimited ``type:path`` resource index."""
    if not resources_text or not want_name:
        return 0
    needle = str(want_name).strip().lower()
    wtype = str(want_type or "").strip().lower()
    for line in str(resources_text).splitlines():
        rtype, _, rname = line.partition(":")
        if wtype in {"checkpoint", "lora"} and rtype != wtype:
            continue
        if needle in rname:
            return 1
    return 0


def _query_sync(query: dict[str, str]) -> dict[str, Any]:
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        raise RuntimeError("asset database not found")

    exclude_project_id = str(query.get("exclude_project_id") or "").strip()[:128]
    exclude_episode_project_id = str(
        query.get("exclude_episode_project_id") or ""
    ).strip()[:128]
    exclude_episode_id = str(query.get("exclude_episode_id") or "").strip()[:128]
    exclude_self_episode_project_id = str(
        query.get("exclude_self_episode_project_id") or ""
    ).strip()[:128]
    exclude_self_episode_id = str(
        query.get("exclude_self_episode_id") or ""
    ).strip()[:128]
    index_path = _index_path()
    has_index = _index_ready()
    want_workflow = query.get("has_workflow") in {"1", "true"}
    want_prompt = query.get("has_prompt") in {"1", "true"}
    want_resource = (query.get("resource") or "").strip().lower()
    want_resource_type = (query.get("resource_type") or "").strip().lower()
    if (want_workflow or want_prompt or want_resource) and not has_index:
        return {"error": "index_missing", "index": dict(_INDEX_STATE)}

    use_mv = _mv_usable()
    alias = "mv" if use_mv else "f"
    if use_mv:
        where, params = _build_mv_where(query)
    else:
        where, params = _build_where(query)
    if want_workflow:
        where.append(f"{alias}.has_workflow = 1")
    if want_prompt:
        where.append(f"{alias}.has_prompt = 1")
    if want_resource:
        where.append(f"waxa_match_resource({alias}.resources, ?, ?) = 1")
        params.extend([want_resource, want_resource_type])

    sort = (query.get("sort") or "generated").lower()
    if sort not in SORTS:
        sort = "generated"
    order = "asc" if (query.get("order") or "desc").lower() == "asc" else "desc"

    try:
        limit = int(query.get("limit") or 60)
    except ValueError:
        limit = 60
    limit = max(1, min(200, limit))
    try:
        offset = int(query.get("offset") or 0)
    except ValueError:
        offset = 0
    offset = max(0, offset)

    con = sqlite3.connect(
        _readonly_uri(db_path), uri=True, timeout=15, check_same_thread=False
    )
    con.row_factory = sqlite3.Row
    if want_resource:
        con.create_function("waxa_match_resource", 3, _match_resource)
    try:
        if has_index or use_mv:
            con.execute(
                "attach database ? as waxa", (_readonly_uri(index_path),)
            )
        if has_index and want_resource:
            fcols = {row[1] for row in con.execute("pragma waxa.table_info(flags)").fetchall()}
            has_res_data = (
                "resources" in fcols
                and con.execute("select 1 from waxa.flags where resources is not null limit 1").fetchone() is not None
            )
            if not has_res_data:
                _start_index()
                return {"error": "index_missing", "index": dict(_INDEX_STATE)}
        if (use_mv or has_index) and _prepare_dupes(con):
            where.append(
                _dupe_clause("mv.asset_id" if use_mv else "a.id")
            )
        # Other projects/episodes live in the separate studio SQLite file.
        # Put their asset ids in a keyed temp table once and let SQLite
        # exclude them while sorting/paginating instead of filtering a single
        # page client-side.
        excluded_ids: list[str] = []
        needs_self = bool(
            exclude_self_episode_project_id and exclude_self_episode_id
        )
        if (
            exclude_project_id
            or (exclude_episode_project_id and exclude_episode_id)
            or needs_self
        ):
            try:
                try:
                    from . import studio_db
                except ImportError:
                    import studio_db  # type: ignore
            except Exception as error:  # noqa: BLE001 - keep grid usable
                print(f"[waxa] studio_db unavailable for asset exclusion: {error}")
                studio_db = None
            if studio_db is not None:
                lookups: list[tuple[Any, tuple[str, ...]]] = []
                if exclude_project_id:
                    lookups.append(
                        (studio_db.asset_ids_in_other_projects, (exclude_project_id,))
                    )
                if exclude_episode_project_id and exclude_episode_id:
                    lookups.append(
                        (
                            studio_db.asset_ids_in_other_episodes,
                            (exclude_episode_project_id, exclude_episode_id),
                        )
                    )
                if needs_self:
                    lookups.append(
                        (
                            studio_db.asset_ids_in_episode,
                            (exclude_self_episode_project_id, exclude_self_episode_id),
                        )
                    )
                for fn, args in lookups:
                    try:
                        excluded_ids.extend(fn(*args) or [])
                    except Exception as error:  # noqa: BLE001
                        print(f"[waxa] asset exclusion lookup failed: {error}")
        if excluded_ids:
            try:
                con.execute(
                    "create temp table if not exists waxa_excluded_assets "
                    "(asset_id text primary key)"
                )
                con.executemany(
                    "insert or ignore into waxa_excluded_assets (asset_id) values (?)",
                    [(asset_id,) for asset_id in dict.fromkeys(excluded_ids)],
                )
                id_column = "mv.asset_id" if use_mv else "a.id"
                where.append(
                    "not exists (select 1 from temp.waxa_excluded_assets x "
                    f"where x.asset_id = {id_column})"
                )
            except sqlite3.Error:
                # Never let an optional picker filter break the whole grid.
                pass
        if use_mv:
            # The projection already carries every column this page needs;
            # no JSON extraction, tag subquery or join to the main DB.
            sql = f"""
                select mv.asset_id as id, mv.name, mv.mime_type, mv.created_at,
                       mv.user_metadata, mv.job_id, mv.has_meta,
                       mv.path, mv.size_bytes, mv.mtime_ns,
                       mv.has_workflow, mv.has_prompt,
                       mv.tags as tag_list
                  from waxa.waxa_asset_mv mv
                 where {" and ".join(where)}
                 order by {SORTS_MV[sort]} {order}, mv.asset_id asc
                 limit {limit + 1} offset {offset}
            """
            total_from = "from waxa.waxa_asset_mv mv"
        else:
            join = (
                "left join waxa.flags f on f.content_id = a.content_id"
                if has_index
                else ""
            )
            # LIMIT/OFFSET are inlined, not bound: with a parameterised limit and a
            # filter on top, SQLite stops pushing the limit into the sort and the
            # same page goes from 40 ms to a full second.
            sql = f"""
                select a.id, a.name, a.mime_type, a.created_at, a.user_metadata, a.job_id,
                       a.system_metadata is not null as has_meta,
                       ac.path, ac.size_bytes, ac.mtime_ns,
                       {"f.has_workflow, f.has_prompt," if has_index else ""}
                       (select group_concat(t.tag_name, char(31))
                          from asset_tags t where t.asset_id = a.id) as tag_list
                  from assets a
                  join asset_contents ac on ac.id = a.content_id
                  {join}
                 where {" and ".join(where)}
                 order by {SORTS[sort]} {order}, a.id asc
                 limit {limit + 1} offset {offset}
            """
            total_from = (
                "from assets a join asset_contents ac on ac.id = a.content_id "
                + join
            )
        rows = con.execute(sql, params).fetchall()
        # One extra row answers "is there more" even when hidden duplicates
        # shorten a page.
        has_more = len(rows) > limit
        rows = rows[:limit]
        total = None
        if offset == 0:
            # Exact total only for the first page; "load more" reuses it.
            total = con.execute(
                f"select count(*) {total_from} where {' and '.join(where)}",
                params,
            ).fetchone()[0]
        # Fold metadata/tags from hidden duplicate siblings so keeper cards in the
        # grid display merged tags, rating, and version badge immediately.
        loser_map: dict[str, list[str]] = {
            g["keeper"]: g["losers"] for g in _duplicate_groups() if g.get("keeper") and g.get("losers")
        }
        folded_extra: dict[str, dict[str, Any]] = {}
        page_losers = [
            lid for r in rows if r["id"] in loser_map for lid in loser_map[r["id"]]
        ]
        if page_losers:
            sib_meta: dict[str, dict[str, Any]] = {}
            sib_tags: dict[str, list[str]] = {}
            for i in range(0, len(page_losers), 400):
                chunk = page_losers[i : i + 400]
                cph = ",".join("?" * len(chunk))
                for sr in con.execute(f"select id, user_metadata from assets where id in ({cph})", chunk).fetchall():
                    try:
                        sib_meta[str(sr[0])] = json.loads(sr[1] or "{}") or {}
                    except (TypeError, ValueError):
                        sib_meta[str(sr[0])] = {}
                for tr in con.execute(f"select asset_id, tag_name from asset_tags where asset_id in ({cph})", chunk).fetchall():
                    tname = str(tr[1] or "").strip()
                    if tname and tname != "missing":
                        sib_tags.setdefault(str(tr[0]), []).append(tname)
            for r in rows:
                kid = r["id"]
                lids = loser_map.get(kid)
                if not lids:
                    continue
                extra_tags: list[str] = []
                extra_meta: dict[str, Any] = {}
                for lid in lids:
                    for tname in sib_tags.get(lid, []):
                        if tname not in extra_tags:
                            extra_tags.append(tname)
                    for k, v in sib_meta.get(lid, {}).items():
                        if v not in (None, "", {}) and k not in extra_meta:
                            extra_meta[k] = v
                folded_extra[kid] = {"tags": extra_tags, "meta": extra_meta}
    finally:
        con.close()

    job_ids = [str(row["job_id"]) for row in rows if "job_id" in row.keys() and row["job_id"]]
    durations = _job_durations_map(job_ids)
    items = [_row_to_item(row, has_index, durations) for row in rows]
    if folded_extra:
        for item in items:
            ext = folded_extra.get(item["id"])
            if not ext:
                continue
            for t in ext["tags"]:
                if t not in item["tags"]:
                    item["tags"].append(t)
            em = ext["meta"]
            if not item["rating"] and em.get("waxa_rating") is not None:
                try:
                    item["rating"] = int(em["waxa_rating"])
                except (TypeError, ValueError):
                    pass
            if not item["version"] and em.get("waxa_version"):
                item["version"] = _version_info(em)
    return {
        "assets": items,
        "has_more": has_more,
        "has_index": has_index,
        "total": total,
    }


def _extract_history_duration(entry: Any) -> float | None:
    if not isinstance(entry, dict):
        return None
    status = entry.get("status")
    if not isinstance(status, dict):
        return None
    start_ms = None
    end_ms = None
    for msg in status.get("messages") or []:
        if not (isinstance(msg, (list, tuple)) and len(msg) >= 2 and isinstance(msg[1], dict)):
            continue
        kind, data = msg[0], msg[1]
        ts = data.get("timestamp")
        if ts is None:
            continue
        if kind == "execution_start":
            start_ms = float(ts)
        elif kind in ("execution_success", "execution_error", "execution_interrupted"):
            end_ms = float(ts)
    if start_ms is not None and end_ms is not None and end_ms >= start_ms:
        return round((end_ms - start_ms) / 1000.0, 2)
    return None


def _job_durations_map(job_ids: list[str]) -> dict[str, float]:
    """Resolve generation durations (seconds) from ComfyUI queue history and local cache."""
    unique = list(dict.fromkeys(str(j) for j in job_ids if j))
    if not unique:
        return {}
    out: dict[str, float] = {}
    index_path = _index_path()
    missing: list[str] = []

    if os.path.exists(index_path):
        try:
            con = sqlite3.connect(index_path, timeout=5)
            try:
                has_table = con.execute(
                    "select count(*) from sqlite_master where type='table' and name='job_durations'"
                ).fetchone()[0]
                if has_table:
                    for offset in range(0, len(unique), 500):
                        chunk = unique[offset : offset + 500]
                        ph = ",".join("?" * len(chunk))
                        for jid, dur in con.execute(
                            f"select job_id, duration_sec from job_durations where job_id in ({ph})",
                            chunk,
                        ):
                            out[str(jid)] = float(dur)
            finally:
                con.close()
        except sqlite3.Error:
            pass

    missing = [j for j in unique if j not in out]
    if not missing:
        return out

    found_new: dict[str, float] = {}
    if os.environ.get("WAXA_DISABLE_ROUTES") != "1":
        try:
            from server import PromptServer

            instance = getattr(PromptServer, "instance", None)
            queue = getattr(instance, "prompt_queue", None) if instance else None
            if queue is not None:
                history = queue.get_history()
                for jid in missing:
                    dur = _extract_history_duration(history.get(jid))
                    if dur is not None and dur >= 0:
                        found_new[jid] = dur
                        out[jid] = dur
        except Exception:  # noqa: BLE001
            pass

    if found_new:
        try:
            os.makedirs(os.path.dirname(index_path), exist_ok=True)
            con = sqlite3.connect(index_path, timeout=10)
            try:
                con.execute(
                    "create table if not exists job_durations "
                    "(job_id text primary key, duration_sec real not null)"
                )
                con.executemany(
                    "insert or replace into job_durations (job_id, duration_sec) values (?, ?)",
                    list(found_new.items()),
                )
                con.commit()
            finally:
                con.close()
        except sqlite3.Error:
            pass
    return out


def _row_to_item(
    row: sqlite3.Row, has_index: bool, durations: dict[str, float] | None = None
) -> dict[str, Any]:
    keys = row.keys()
    metadata = {}
    try:
        metadata = json.loads(row["user_metadata"] or "{}") or {}
    except (TypeError, ValueError):
        metadata = {}
    rating = metadata.get("waxa_rating")
    try:
        rating = int(rating) if rating is not None else 0
    except (TypeError, ValueError):
        rating = 0

    tags = [tag for tag in (row["tag_list"] or "").split("\x1f") if tag]
    path = row["path"] or ""
    mime = row["mime_type"] or ""
    preview = _preview_url(row["id"], path, mime)
    source, relative = _split_root(path)
    subfolder, _, filename = relative.rpartition("/")
    item = {
        "id": row["id"],
        "name": row["name"],
        "kind": _media_kind(path, mime),
        "source": source,
        "filename": filename or (row["name"] or ""),
        "subfolder": subfolder,
        "mime_type": mime or None,
        "path": path,
        "size": row["size_bytes"],
        "mtime": row["mtime_ns"],
        "created_at": row["created_at"],
        "rating": rating,
        "tags": tags,
        "preview_url": preview,
        "has_metadata": bool(row["has_meta"]),
        "version": _version_info(metadata),
    }
    if has_index and "has_workflow" in keys:
        item["has_workflow"] = bool(row["has_workflow"])
        item["has_prompt"] = bool(row["has_prompt"])
    if "job_id" in keys and row["job_id"]:
        dur = (durations or {}).get(str(row["job_id"]))
        if dur is not None:
            item["gen_duration"] = dur
    return item


def _version_info(metadata: Any) -> dict[str, Any] | None:
    """The version set an asset belongs to, as the grid and the editor need it.

    ``waxa_version`` is ``{"set": id, "index": 3, "main": true}``: the id names
    the set, the index is its position in it, and ``main`` marks the one a
    project pulls by default. Anything malformed reads as "no version", so a
    hand-edited library cannot break the list.
    """
    if not isinstance(metadata, dict):
        return None
    raw = metadata.get("waxa_version")
    if not isinstance(raw, dict):
        return None
    set_id = str(raw.get("set") or "").strip()
    if not set_id:
        return None
    try:
        index = int(raw.get("index") or 0)
    except (TypeError, ValueError):
        index = 0
    return {"set": set_id, "index": index, "main": bool(raw.get("main"))}


def _versions_with_con(
    con: sqlite3.Connection, asset_id: str, dupe: str
) -> dict[str, Any]:
    row = con.execute(
        f"select a.user_metadata from assets a where a.id = ? {dupe}",
        (asset_id,),
    ).fetchone()
    if row is None:
        return {"set": None, "versions": []}
    try:
        metadata = json.loads(row["user_metadata"] or "{}") or {}
    except (TypeError, ValueError):
        metadata = {}
    version = _version_info(metadata)
    if version is None:
        return {"set": None, "versions": []}
    rows = con.execute(
        "select a.id, a.name, a.created_at, a.user_metadata, a.mime_type, "
        "ac.path, ac.size_bytes "
        "from assets a join asset_contents ac on ac.id = a.content_id "
        "where json_extract(a.user_metadata, '$.waxa_version.set') = ? "
        f"{dupe}",
        (version["set"],),
    ).fetchall()
    versions = []
    for item in rows:
        try:
            item_meta = json.loads(item["user_metadata"] or "{}") or {}
        except (TypeError, ValueError):
            item_meta = {}
        info = _version_info(item_meta) or {"set": version["set"], "index": 0, "main": False}
        path = item["path"] or ""
        versions.append(
            {
                "id": item["id"],
                "name": item["name"],
                "created_at": item["created_at"],
                "kind": _media_kind(path, item["mime_type"] or ""),
                "size": item["size_bytes"],
                "preview_url": _preview_url(item["id"], path, item["mime_type"] or ""),
                "version": info,
            }
        )
    versions.sort(key=lambda row: (row["version"]["index"], row["created_at"] or ""))
    return {"set": version["set"], "versions": versions}


def _versions_sync(asset_id: str) -> dict[str, Any]:
    """Every member of one asset's version set, oldest first.

    The grid only shows the main member, so this is how a caller learns what
    else exists: the detail page draws them as a strip, and the project editor
    will offer them as the takes a clip can point at.
    """
    db_path = _assets_db_path()
    if not os.path.exists(db_path) or not asset_id:
        return {"set": None, "versions": []}
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        # The hidden-duplicate clause needs its temp table; without duplicates
        # there is no table and no clause to add.
        dupe = f"and {_dupe_clause('a.id')}" if _prepare_dupes(con) else ""
        return _versions_with_con(con, asset_id, dupe)
    finally:
        con.close()


def _versions_batch_sync(ids: list[str]) -> dict[str, Any]:
    """Resolve several version strips over one connection."""

    wanted = list(dict.fromkeys(str(i).strip() for i in ids if str(i or "").strip()))[:200]
    if not wanted:
        return {}
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {asset_id: {"set": None, "versions": []} for asset_id in wanted}
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        dupe = f"and {_dupe_clause('a.id')}" if _prepare_dupes(con) else ""
        return {
            asset_id: _versions_with_con(con, asset_id, dupe)
            for asset_id in wanted
        }
    finally:
        con.close()


def _split_root(path: str) -> tuple[str, str]:
    """Split an absolute path into (root name, relative path with '/' separators)."""
    # ComfyUI stores Windows paths with backslashes, but a manually imported
    # asset (or a future frontend) may use forward slashes; compare normalized
    # forms so both shapes resolve to the same root.
    normalized = os.path.normpath(path or "")
    lowered = normalized.lower()
    for name, prefix in _root_prefixes().items():
        if not prefix:
            continue
        base = os.path.normpath(prefix)
        if lowered == base.lower() or lowered.startswith(base.lower() + os.sep):
            relative = normalized[len(base):].lstrip("\\/")
            return name, relative.replace("\\", "/")
    return "", ""


def _media_kind(path: str, mime: str) -> str:
    lowered = (mime or "").lower()
    for kind in ("image", "video", "audio"):
        if lowered.startswith(kind + "/"):
            return kind
    low_path = (path or "").lower()
    for kind, extensions in EXTENSION_GROUPS.items():
        if low_path.endswith(extensions):
            return kind
    return "other"


def _preview_url(asset_id: str, path: str, mime: str) -> str | None:
    if os.environ.get("WAXA_DISABLE_ROUTES") != "1":
        try:
            from app.assets.services.preview_rules import view_url

            url = view_url(path)
            if url:
                return url
        except Exception:  # noqa: BLE001 - preview is optional
            pass
    source, relative = _split_root(path)
    if source in {"output", "input", "temp"} and relative:
        from urllib.parse import quote

        sub, _, fn = relative.rpartition("/")
        return f"/view?filename={quote(fn)}&subfolder={quote(sub)}&type={source}"
    if mime.startswith(("image/", "video/", "audio/")) or path.lower().endswith(
        EXTENSION_GROUPS["image"] + EXTENSION_GROUPS["video"] + EXTENSION_GROUPS["audio"]
    ):
        return f"/api/assets/{asset_id}/content?disposition=inline"
    return None


# ----------------------------------------------------------------------- metadata


_LORA_CLASSES = {"LoraLoader", "LoraLoaderModelOnly"}
_CKPT_CLASSES = {"CheckpointLoaderSimple", "CheckpointLoader"}
_UNET_CLASSES = {"UNETLoader"}
_TEXT_CLASSES = {
    "CLIPTextEncode",
    "CLIPTextEncodeSDXL",
    "CLIPTextEncodeFlux",
    "TextEncodeQwenImage",
    "PrimitiveStringMultiline",
    "PrimitiveString",
}


def _link_node(graph: dict[str, Any], value: Any) -> dict[str, Any] | None:
    """Resolve a ``["node_id", slot]`` link to the node it points at."""
    if not isinstance(value, (list, tuple)) or not value:
        return None
    node = graph.get(str(value[0]))
    return node if isinstance(node, dict) else None


def _resolve(graph: dict[str, Any], value: Any, depth: int = 0) -> Any:
    """Follow a link until a literal value appears (seed/value/text nodes)."""
    if depth > 8 or not isinstance(value, (list, tuple)) or not value:
        return value
    node = graph.get(str(value[0]))
    if not isinstance(node, dict):
        return value
    inputs = node.get("inputs") or {}
    for key in ("value", "string", "text", "int", "float", "seed", "number", "prompt"):
        if key in inputs:
            found = _resolve(graph, inputs[key], depth + 1)
            if not isinstance(found, (list, tuple)):
                return found
    widgets = node.get("widgets_values")
    if isinstance(widgets, (list, tuple)) and widgets:
        if not isinstance(widgets[0], (list, tuple, dict)):
            return widgets[0]
    return value


def _node_text(graph: dict[str, Any], node: dict[str, Any] | None) -> str | None:
    if not node:
        return None
    inputs = node.get("inputs") or {}
    for key in ("text", "text_g", "text_l", "prompt", "positive", "value"):
        value = _resolve(graph, inputs.get(key))
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _as_float(value: Any) -> float | None:
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def _extract_comfy(graph: dict[str, Any], result: dict[str, Any]) -> None:
    """Pull prompt, sampler settings and model/loras out of an API-format graph."""
    nodes = [node for node in graph.values() if isinstance(node, dict)]
    result["node_count"] = len(nodes)

    resources: list[dict[str, Any]] = []
    for node in nodes:
        cls = str(node.get("class_type") or "")
        low = cls.lower()
        inputs = node.get("inputs") or {}
        name = inputs.get("ckpt_name") or inputs.get("unet_name")
        if isinstance(name, str) and (
            "checkpoint" in low or ("unet" in low and "loader" in low)
        ):
            resources.append({"type": "checkpoint", "name": name})
        elif isinstance(inputs.get("lora_name"), str):
            entry = {"type": "lora", "name": inputs["lora_name"]}
            weight = _as_float(
                _resolve(graph, inputs.get("strength_model", inputs.get("strength")))
            )
            if weight is not None:
                entry["weight"] = weight
            resources.append(entry)
        elif isinstance(inputs.get("loras"), list):
            # LoRA Manager stacks everything in one node and marks the enabled
            # rows with `active`; disabled rows were not used for this image.
            for item in inputs["loras"]:
                if not isinstance(item, dict) or not item.get("active"):
                    continue
                lora_name = item.get("name")
                if not isinstance(lora_name, str):
                    continue
                entry = {"type": "lora", "name": lora_name}
                weight = _as_float(item.get("strength"))
                if weight is not None:
                    entry["weight"] = weight
                resources.append(entry)
    result["resources"] = resources

    # Prefer the sampler wiring: it tells positive from negative, and avoids
    # mistaking a refiner or an upscale prompt for the main one.
    sampler = next(
        (n for n in nodes if str(n.get("class_type", "")).startswith("KSampler")),
        None,
    )
    if sampler:
        inputs = sampler.get("inputs") or {}
        positive = _node_text(graph, _link_node(graph, inputs.get("positive")))
        negative = _node_text(graph, _link_node(graph, inputs.get("negative")))
        if positive:
            result["prompt"] = positive
        if negative:
            result["negative_prompt"] = negative

        params = result["params"]
        for key in ("steps", "cfg", "seed", "noise_seed"):
            value = _resolve(graph, inputs.get(key))
            if isinstance(value, (int, float)):
                params["seed" if key == "noise_seed" else key] = value
        for key in ("sampler_name", "scheduler"):
            value = _resolve(graph, inputs.get(key))
            if isinstance(value, str):
                params[key] = value
        denoise = _as_float(_resolve(graph, inputs.get("denoise")))
        if denoise is not None:
            params["denoise"] = denoise

    if result["params"].get("seed") is None:
        # SamplerCustomAdvanced wires its seed through a RandomNoise node, so
        # the KSampler branch above never sees it. A real seed of 0 must not
        # fall through to the RandomNoise lookup and get overwritten.
        for node in nodes:
            value = _resolve(graph, (node.get("inputs") or {}).get("noise_seed"))
            if isinstance(value, int):
                result["params"]["seed"] = value
                break

    if not result.get("prompt"):
        texts = [
            text
            for node in nodes
            if node.get("class_type") in _TEXT_CLASSES
            for text in [_node_text(graph, node)]
            if text
        ]
        if texts:
            result["prompt"] = max(texts, key=len)

    for node in nodes:
        cls = node.get("class_type")
        inputs = node.get("inputs") or {}
        if cls in {
            "EmptyLatentImage",
            "EmptySD3LatentImage",
            "EmptyHunyuanLatentVideo",
        }:
            width = _resolve(graph, inputs.get("width"))
            height = _resolve(graph, inputs.get("height"))
            if isinstance(width, int) and isinstance(height, int):
                result["params"]["width"] = width
                result["params"]["height"] = height
        elif cls == "CLIPSetLastLayer":
            layer = _resolve(graph, inputs.get("stop_at_clip_layer"))
            if isinstance(layer, int):
                result["params"]["clip_skip"] = max(1, abs(layer) - 1)


def _extract_a1111(text: str, result: dict[str, Any]) -> None:
    """Fallback for ``parameters`` text written by A1111-style samplers."""
    # Some save nodes append a Civitai resource list; it is not part of the prompt.
    body = text.split("Civitai resources:")[0].rstrip(" ,\n")
    tail = ""
    marker = "\nNegative prompt:"
    if marker in body:
        body, rest = body.split(marker, 1)
        negative, sep, rest_tail = rest.partition("\nSteps:")
        result["negative_prompt"] = negative.strip() or None
        tail = ("Steps:" + rest_tail) if sep else ""
    elif "\nSteps:" in body:
        body, tail = body.split("\nSteps:", 1)
        tail = "Steps:" + tail
    result["prompt"] = body.strip() or None

    params = result["params"]
    for raw_key, raw_value in re.findall(r"([A-Za-z ]+):\s*([^,\n]+)", tail):
        key = raw_key.strip().lower()
        value = raw_value.strip()
        try:
            if key == "steps" and value.isdigit():
                params["steps"] = int(value)
            elif key == "cfg scale":
                params["cfg"] = float(value)
            elif key == "seed" and value.isdigit():
                params["seed"] = int(value)
            elif key == "sampler":
                params["sampler_name"] = value
            elif key == "size" and "x" in value:
                width, _, height = value.partition("x")
                params["width"] = int(width)
                params["height"] = int(height)
        except ValueError:
            continue


_VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".mkv", ".m4v", ".avi"}


def _video_container_meta(path: str) -> dict[str, Any] | None:
    """Read container tags and stream size without decoding frames.

    ComfyUI's SaveVideo writes the API prompt (and, when enabled, the UI
    workflow) into the MP4/WebM container, so PyAV gets both for free.
    """
    try:
        import av
    except ImportError:
        return None
    try:
        with av.open(path) as container:
            tags = {
                str(key).lower(): value
                for key, value in dict(container.metadata or {}).items()
                if isinstance(value, str)
            }
            width = height = duration = fps = None
            stream = next(
                (item for item in container.streams if item.type == "video"), None
            )
            if stream is not None:
                width = stream.codec_context.width
                height = stream.codec_context.height
                if stream.average_rate:
                    fps = _as_float(float(stream.average_rate))
                if stream.duration is not None and stream.time_base is not None:
                    duration = _as_float(float(stream.duration * stream.time_base))
            if duration is None and container.duration is not None:
                duration = _as_float(float(container.duration / av.time_base))
    except Exception:  # noqa: BLE001 - a broken container is just "no metadata"
        return None
    return {
        "tags": tags,
        "width": width,
        "height": height,
        "duration": duration,
        "fps": fps,
    }


def read_generation_meta(path: str) -> dict[str, Any]:
    """Prompt / workflow / resources for an image or video output file.

    Shared by ``/waxa/assets/meta`` (lightbox panel) and the output organiser
    (``<finetuned model name>`` and friends need the same graph).
    """
    meta: dict[str, Any] = {
        "prompt": None,
        "negative_prompt": None,
        "resources": [],
        "params": {},
        "title": "",
        "workflow": None,
        "raw_parameters": None,
        "node_count": 0,
    }
    extension = os.path.splitext(path)[1].lower()
    tags: dict[str, Any] = {}
    if extension in _VIDEO_EXTENSIONS:
        detail = _video_container_meta(path)
        if detail is None:
            return meta
        tags = detail["tags"]
        for key in ("width", "height", "duration", "fps"):
            value = detail.get(key)
            if value:
                meta["params"][key] = value
    else:
        try:
            from PIL import Image

            with Image.open(path) as image:
                tags = {
                    str(key): value
                    for key, value in dict(image.info).items()
                    if isinstance(value, str)
                }
                meta["params"]["width"] = image.width
                meta["params"]["height"] = image.height
        except Exception:  # noqa: BLE001 - unreadable file still lists
            return meta

    for key in ("title", "Title", "name"):
        value = tags.get(key)
        if isinstance(value, str) and value.strip():
            meta["title"] = value.strip()
            break

    workflow = tags.get("workflow")
    if isinstance(workflow, str) and workflow.strip():
        meta["workflow"] = workflow
    raw = tags.get("parameters")
    if isinstance(raw, str) and raw.strip():
        meta["raw_parameters"] = raw
        _extract_a1111(raw, meta)

    prompt_json = tags.get("prompt")
    if isinstance(prompt_json, str) and prompt_json.strip():
        try:
            graph = json.loads(prompt_json)
        except ValueError:
            graph = None
        if isinstance(graph, dict):
            try:
                _extract_comfy(graph, meta)
            except Exception:  # noqa: BLE001 - malformed graph must not 500
                pass
    return meta


def _media_root_for(path: str) -> str | None:
    """Return the media root a file belongs to, or ``None`` when outside them."""
    target = os.path.abspath(path)
    for prefix in _root_prefixes().values():
        base = os.path.abspath(prefix)
        if not base:
            continue
        try:
            if os.path.commonpath([base, target]) == base:
                return base
        except ValueError:  # different drives
            continue
    return None


def _delete_sync(asset_id: str, delete_file: bool) -> dict[str, Any]:
    """Delete an asset record, optionally removing the file from disk too.

    The file is only unlinked when no other asset record still points at the
    same content and the path lives inside output/input/temp. The core API only
    drops the reference, so this is the explicit "delete from disk" path.
    """
    if not asset_id:
        return {"error": "asset_not_found"}
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {"error": "asset_not_found"}

    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    try:
        row = con.execute(
            "select a.content_id, ac.path from assets a "
            "join asset_contents ac on ac.id = a.content_id where a.id = ?",
            (asset_id,),
        ).fetchone()
        # Archiving one tile has to clear every row for that file, otherwise a
        # duplicate registered by ComfyUI's indexer becomes the next tile the
        # user sees after the refresh — the classic "it will not go away".
        same_file: list[tuple[str, str]] = []
        if row and row[1]:
            same_file = [
                (item[0], item[1])
                for item in con.execute(
                    "select a.id, a.content_id from assets a join asset_contents ac "
                    "on ac.id = a.content_id where lower(ac.path) = lower(?)",
                    (row[1],),
                )
            ]
    finally:
        con.close()
    if not row:
        return {"error": "asset_not_found"}
    content_id, path = row[0], row[1] or ""
    targets = [asset_id] + [item[0] for item in same_file if item[0] != asset_id]
    content_ids = {content_id, *(item[1] for item in same_file)}

    removed = 0
    delete_asset_reference = None
    if os.environ.get("WAXA_DISABLE_ROUTES") != "1":
        try:
            from app.assets.services.asset_management import delete_asset_reference
        except ImportError:
            delete_asset_reference = None

    if delete_asset_reference is not None:
        for target in targets:
            try:
                delete_asset_reference(reference_id=target)
                removed += 1
            except ValueError:
                if target == asset_id:
                    return {"error": "asset_not_found"}
            except PermissionError as error:
                if target == asset_id:
                    _common().log_exception("delete_forbidden", error)
                    return {"error": "forbidden", "message": "该资产受保护，无法删除。"}
    else:
        con = sqlite3.connect(db_path, timeout=15)
        try:
            ph = ",".join("?" * len(targets))
            con.execute(f"delete from asset_tags where asset_id in ({ph})", targets)
            cur = con.execute(f"delete from assets where id in ({ph})", targets)
            removed = cur.rowcount or 0
            for cid in content_ids:
                if cid:
                    still = con.execute("select 1 from assets where content_id = ? limit 1", (cid,)).fetchone()
                    if not still:
                        con.execute("delete from asset_contents where id = ?", (cid,))
            con.commit()
        finally:
            con.close()

    result: dict[str, Any] = {
        "deleted": True,
        "file_removed": False,
        "path": path,
        "records_removed": removed,
    }
    _reset_dupe_cache()
    if not delete_file or not path:
        return result
    if _media_root_for(path) is None:
        result["reason"] = "outside_media_roots"
        return result

    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    try:
        remaining = con.execute(
            "select count(*) from assets a join asset_contents ac "
            "on ac.id = a.content_id where lower(ac.path) = lower(?)",
            (path,),
        ).fetchone()[0]
    finally:
        con.close()
    if remaining:
        # Still referenced (another record, another content): keep the file.
        result["reason"] = "content_shared"
        return result

    try:
        if os.path.isfile(path):
            os.remove(path)
            result["file_removed"] = True
    except OSError as error:
        _common().log_exception("unlink", error)
        result["reason"] = "unlink_failed"

    try:
        index_path = _index_path()
        if os.path.exists(index_path):
            index = sqlite3.connect(index_path, timeout=15)
            try:
                for cid in content_ids:
                    index.execute("delete from flags where content_id = ?", (cid,))
                index.commit()
            finally:
                index.close()
    except Exception:  # noqa: BLE001 - a stale flag is pruned on next rebuild
        pass
    return result


def _safe_folder(value: str) -> str | None:
    """Normalize a user-supplied folder under a media root.

    Returns ``""`` for the root itself, a ``/``-joined relative path otherwise,
    and ``None`` when the value tries to leave the root (absolute path, drive
    letter, ``..`` segment, wildcard-ish residue). The caller answers 400.
    """
    text = (value or "").strip().replace("\\", "/")
    text = re.sub(r"/+", "/", text).strip("/")
    if not text:
        return ""
    if os.path.isabs(text) or re.match(r"^[A-Za-z]:", text):
        return None
    parts = []
    for part in text.split("/"):
        if part in {"", ".", ".."} or part.endswith(":"):
            return None
        cleaned = re.sub(r'[<>:"|?*\x00-\x1f]', "", part).strip()
        if not cleaned:
            return None
        parts.append(cleaned)
    return "/".join(parts)


def _unique_path(folder: str, filename: str) -> str:
    """A free path inside ``folder``: ``clip.mp4`` → ``clip-1.mp4`` → …"""
    stem, extension = os.path.splitext(filename)
    candidate = os.path.join(folder, filename)
    counter = 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem}-{counter}{extension}")
        counter += 1
    return candidate


def _move_sync(asset_id: str, folder: str) -> dict[str, Any]:
    """Move one asset's file into a subfolder of its own media root.

    The record is retargeted instead of rescanned: the bytes are the same file,
    so ratings, tags and sidecar flags stay attached and no open ComfyUI tab
    drops its asset list for a multi-second walk of the output tree.
    """
    if not asset_id:
        return {"error": "asset_not_found"}
    target_folder = _safe_folder(folder)
    if target_folder is None:
        return {"error": "invalid_folder"}

    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {"error": "asset_not_found"}
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    try:
        row = con.execute(
            "select ac.path from assets a "
            "join asset_contents ac on ac.id = a.content_id where a.id = ?",
            (asset_id,),
        ).fetchone()
    finally:
        con.close()
    if not row:
        return {"error": "asset_not_found"}

    path = row[0] or ""
    source, _relative = _split_root(path)
    prefix = _root_prefixes().get(source)
    if not prefix:
        # Outside output / input / temp: the manager does not own that file.
        return {"error": "outside_media_roots"}
    if not os.path.isfile(path):
        return {"error": "file_missing"}

    destination_dir = os.path.join(prefix, *target_folder.split("/")) if target_folder else prefix
    current_dir = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(destination_dir, exist_ok=True)
    except OSError as error:
        _common().log_exception("mkdir", error)
        return {"error": "mkdir_failed", "message": "创建目标文件夹失败，请稍后重试。"}
    if os.path.abspath(destination_dir) == current_dir:
        return {"ok": True, "path": path, "unchanged": True}

    target = _unique_path(destination_dir, os.path.basename(path))
    try:
        shutil.move(path, target)
    except OSError as error:
        _common().log_exception("move", error)
        return {"error": "move_failed", "message": "移动文件失败，请稍后重试。"}

    try:
        from .organize import _reseed_output, _retarget_content
    except ImportError:  # loaded as a top-level module by ComfyUI
        from organize import _reseed_output, _retarget_content  # type: ignore[no-redef]

    retargeted, _retarget_error = _retarget_content(path, target)
    if not retargeted:
        # The row still points at the old path; ask ComfyUI to walk output so
        # the asset does not disappear from the list until the next restart.
        _reseed_output()
    _reset_dupe_cache()
    return {"ok": True, "path": target, "from": path}


def _move_batch_sync(ids: list[str], folder: str) -> dict[str, Any]:
    """Move a selection in one worker thread instead of one thread per id."""

    moved: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for asset_id in ids[:500]:
        result = _move_sync(str(asset_id), folder)
        if result.get("ok"):
            moved.append(result)
        else:
            failed.append({"id": asset_id, **result})
    return {
        "moved": len(moved),
        "failed": len(failed),
        "items": moved,
        "errors": failed,
    }


def _asset_batch_sync(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """One-thread dispatcher for bulk rating/tag/delete actions."""

    db_path = _assets_db_path()
    if not db_path or not os.path.exists(db_path):
        return {"ok": False, "error": "asset_database_unavailable"}, 409
    action = str(payload.get("action") or "").strip().lower()
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        return {"ok": False, "error": "ids_required"}, 400
    ids = [str(value) for value in ids][:500]
    if action in {"rate", "rating"}:
        result = waxa_asset_batch.batch_rate(
            db_path, ids, payload.get("rating", 0)
        )
    elif action in {"tag_add", "tags_add", "add_tags"}:
        result = waxa_asset_batch.batch_tags(
            db_path, ids, payload.get("tags") or [], remove=False
        )
    elif action in {"tag_remove", "tags_remove", "remove_tags"}:
        result = waxa_asset_batch.batch_tags(
            db_path, ids, payload.get("tags") or [], remove=True
        )
    elif action in {"delete", "archive", "delete_file"}:
        delete_file = bool(payload.get("delete_file")) or action == "delete_file"
        result = waxa_asset_batch.batch_delete(
            ids, delete_file, _delete_sync
        )
    else:
        return {"ok": False, "error": "unknown_action"}, 400
    _reset_dupe_cache()
    if not result.get("ok"):
        return result, 400
    result["action"] = action
    return result, 200


def _zip_sync(ids: list[str]) -> dict[str, Any]:
    """Pack the files behind ``ids`` into one zip in ComfyUI's temp directory.

    Media is already compressed, so ``ZIP_STORED`` keeps this a pure copy — no
    point burning CPU to save nothing. Missing files are skipped and reported
    instead of aborting the archive.
    """
    wanted = [asset_id for asset_id in ids if asset_id]
    if not wanted:
        return {"error": "ids_required"}
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {"error": "asset_not_found"}
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    try:
        marks = ",".join("?" for _ in wanted)
        rows = con.execute(
            f"select a.id, a.name, ac.path from assets a "
            f"join asset_contents ac on ac.id = a.content_id "
            f"where a.id in ({marks})",
            wanted,
        ).fetchall()
    finally:
        con.close()
    paths = [(row[0], row[1], row[2] or "") for row in rows]

    try:
        import folder_paths

        temp_root = folder_paths.get_temp_directory()
    except Exception:  # noqa: BLE001 - outside ComfyUI (tests)
        temp_root = tempfile.gettempdir()
    try:
        os.makedirs(temp_root, exist_ok=True)
    except OSError:
        temp_root = tempfile.gettempdir()

    purge_stale_archives(temp_root)
    handle, archive = tempfile.mkstemp(prefix="waxa-", suffix=".zip", dir=temp_root)
    os.close(handle)
    added = 0
    missing: list[str] = []
    used: set[str] = set()
    try:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for _asset_id, name, path in paths:
                if not path or not os.path.isfile(path):
                    missing.append(name or path or "?")
                    continue
                entry = os.path.basename(path)
                if entry.lower() in used:
                    stem, extension = os.path.splitext(entry)
                    counter = 1
                    while f"{stem}-{counter}{extension}".lower() in used:
                        counter += 1
                    entry = f"{stem}-{counter}{extension}"
                used.add(entry.lower())
                zf.write(path, arcname=entry)
                added += 1
    except Exception as error:  # noqa: BLE001 - report, never 500 the browser
        try:
            os.remove(archive)
        except OSError:
            pass
        _common().log_exception("zip", error)
        return {"error": "zip_failed", "message": "打包失败，请稍后重试。"}
    if not added:
        try:
            os.remove(archive)
        except OSError:
            pass
        return {"error": "nothing_to_pack"}
    return {"path": archive, "count": added, "missing": missing}


def purge_stale_archives(temp_root: str) -> None:
    """Drop zips left behind by a browser that cancelled the download."""
    cutoff = time.time() - 3600
    try:
        names = os.listdir(temp_root)
    except OSError:
        return
    for name in names:
        if not (name.startswith("waxa-") and name.endswith(".zip")):
            continue
        full = os.path.join(temp_root, name)
        try:
            if os.path.getmtime(full) < cutoff:
                os.remove(full)
        except OSError:
            continue


def _meta_sync(asset_id: str, light: bool = False) -> dict[str, Any] | None:
    if not asset_id:
        return None
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return None
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            "select a.name, a.mime_type, a.job_id, ac.path "
            "from assets a join asset_contents ac on ac.id = a.content_id "
            "where a.id = ?",
            (asset_id,),
        ).fetchone()
    finally:
        con.close()
    if not row:
        return None

    path = row["path"] or ""
    mime = str(row["mime_type"] or "").lower()
    # Audio used to fall through to "image", which made the browser render an
    # <img> around a .flac and show a broken tile.
    if mime.startswith("video/"):
        kind = "video"
    elif mime.startswith("audio/"):
        kind = "audio"
    else:
        kind = "image"
    job_id = str(row["job_id"] or "")
    gen_dur = _job_durations_map([job_id]).get(job_id) if job_id else None
    try:
        try:
            from . import studio_db
        except ImportError:
            import studio_db  # type: ignore

        projects = studio_db.projects_for_asset(asset_id)
    except Exception:  # noqa: BLE001
        projects = []

    result: dict[str, Any] = {
        "id": asset_id,
        "name": row["name"],
        "kind": kind,
        "gen_duration": gen_dur,
        "projects": projects,
        **read_generation_meta(path),
    }
    # A workflow graph is easily hundreds of kilobytes, and the lightbox asks for
    # one per swipe. The light copy keeps the fact, not the graph.
    result["has_workflow"] = bool(result.get("workflow"))
    if light:
        result["workflow"] = None
    if not path or not os.path.exists(path):
        return result
    return result


# ----------------------------------------------------------------------- folders


def _folders_sync(root_name: str, rel_path: str, include_hidden: bool = False) -> dict[str, Any]:
    """Immediate subfolders (with media counts) under one asset root.

    ``include_hidden`` is what the settings picker uses: dot folders and the
    ones already hidden have to stay visible there, otherwise they could never
    be picked or un-picked.
    """
    prefixes = _root_prefixes()
    name = (root_name or "output").strip().lower()
    if name not in {"output", "input", "temp"}:
        return {"error": "unknown_root", "root": name, "path": "", "folders": []}
    base = os.path.abspath(prefixes[name])
    rel = _relative_folder(rel_path)
    target = os.path.abspath(os.path.join(base, *rel.split("/")))
    try:
        inside = os.path.commonpath([base, target]) == base
    except ValueError:
        inside = False
    if not inside:
        return {"error": "outside_root", "root": name, "path": "", "folders": []}

    hidden = set() if include_hidden else set(_hidden_folders())

    folders: list[dict[str, Any]] = []
    files = 0
    try:
        entries = list(os.scandir(target))
    except OSError:
        return {"error": "not_found", "root": name, "path": rel, "folders": []}

    hidden_norm = {item.replace("\\", "/").strip("/").lower() for item in hidden if item}
    for entry in entries:
        try:
            if entry.is_dir():
                folder_path = f"{rel}/{entry.name}".strip("/")
                folder_norm = folder_path.replace("\\", "/").lower()
                if not include_hidden:
                    if entry.name.startswith("."):
                        continue
                    if any(
                        folder_norm == item or folder_norm.startswith(item + "/")
                        for item in hidden_norm
                    ):
                        continue
                direct = 0
                children = 0
                try:
                    with os.scandir(entry.path) as inner:
                        for item in inner:
                            try:
                                if item.is_dir():
                                    if include_hidden or not item.name.startswith("."):
                                        children += 1
                                elif item.name.lower().endswith(MEDIA_EXTENSIONS):
                                    direct += 1
                            except OSError:
                                continue
                except OSError:
                    pass
                folders.append(
                    {
                        "name": entry.name,
                        "path": folder_path,
                        "files": direct,
                        "has_children": children > 0,
                    }
                )
            elif entry.name.lower().endswith(MEDIA_EXTENSIONS):
                files += 1
        except OSError:
            continue

    folders.sort(key=lambda item: item["name"].lower())
    return {
        "root": name,
        "path": rel,
        "parent": rel.rpartition("/")[0] if rel else "",
        "files": files,
        "folders": folders,
    }


# --------------------------------------------------------------------------- index


def _set_index_state(**values: Any) -> None:
    with _INDEX_LOCK:
        _INDEX_STATE.update(values)


def _index_status() -> dict[str, Any]:
    with _INDEX_LOCK:
        status = dict(_INDEX_STATE)
    path = _index_path()
    ready = _index_ready()
    status["ready"] = ready
    status["path"] = path
    # Counts live in the file, not in this process: after a restart the in-memory
    # state is idle with zeros, which would under-report an existing index.
    if ready and status["state"] != "running":
        try:
            con = sqlite3.connect(path, timeout=5)
            try:
                row = con.execute(
                    "select count(*), coalesce(sum(has_workflow), 0), "
                    "coalesce(sum(has_prompt), 0) from flags"
                ).fetchone()
            finally:
                con.close()
            status["scanned"] = int(row[0])
            status["total"] = int(row[0])
            status["has_workflow"] = int(row[1])
            status["has_prompt"] = int(row[2])
            if status["state"] == "idle":
                status["state"] = "done"
        except sqlite3.Error:
            pass
    try:
        mv_state = waxa_assets_mv.build_state(path)
        mv_state["current"] = waxa_assets_mv.is_current(_assets_db_path(), path)
        status["materialized"] = mv_state
    except Exception as error:  # noqa: BLE001
        _common().log_exception("materialized_state", error)
        status["materialized"] = {
            "state": "error",
            "error": "state_unavailable",
            "message": "物化状态暂不可用。",
            "current": False,
        }
    return status


def _build_index_blocking() -> None:
    index: sqlite3.Connection | None = None
    try:
        from PIL import Image

        index_path = _index_path()
        os.makedirs(os.path.dirname(index_path), exist_ok=True)
        index = sqlite3.connect(index_path, timeout=30)
        index.execute("pragma journal_mode=wal")
        index.execute(
            """
            create table if not exists flags (
                content_id text primary key,
                path text,
                mtime_ns integer,
                has_workflow integer not null default 0,
                has_prompt integer not null default 0,
                checked_at real,
                resources text
            )
            """
        )
        fcols = {row[1] for row in index.execute("pragma table_info(flags)").fetchall()}
        if "resources" not in fcols:
            index.execute("alter table flags add column resources text")
        index.commit()

        source = sqlite3.connect(
            _readonly_uri(_assets_db_path()), uri=True, timeout=15
        )
        try:
            rows = source.execute(
                """
                select distinct a.content_id, ac.path, ac.mtime_ns
                  from assets a
                  join asset_contents ac on ac.id = a.content_id
                 where ac.is_missing = 0
                   and lower(ac.path) like '%.png'
                """
            ).fetchall()
            # Content rows are shared by deduplicated assets and are only
            # removed when the last reference is gone. Prune sidecar flags
            # whose content was physically deleted, but keep flags for
            # contents that still exist even if every asset row was deleted.
            all_content_ids = {
                row[0] for row in source.execute("select id from asset_contents")
            }
        finally:
            source.close()

        known = {
            row[0]: (row[1], row[2])
            for row in index.execute("select content_id, mtime_ns, resources from flags")
        }
        stale = [content_id for content_id in known if content_id not in all_content_ids]
        if stale:
            index.executemany(
                "delete from flags where content_id = ?",
                [(content_id,) for content_id in stale],
            )
            index.commit()
        _set_index_state(total=len(rows), scanned=0, state="running")

        scanned = 0
        workflows = 0
        prompts = 0
        for content_id, path, mtime_ns in rows:
            prev = known.get(content_id)
            if prev is not None and prev[0] == mtime_ns and prev[1] is not None:
                scanned += 1
                if scanned % 500 == 0:
                    _set_index_state(scanned=scanned)
                continue
            has_workflow = 0
            has_prompt = 0
            resources_text = ""
            try:
                with Image.open(path) as image:
                    info = image.info
                has_workflow = 1 if "workflow" in info else 0
                has_prompt = 1 if ("prompt" in info or "parameters" in info) else 0
                res_lines: list[str] = []
                if info.get("prompt"):
                    try:
                        graph = json.loads(info["prompt"])
                        if isinstance(graph, dict):
                            parsed: dict[str, Any] = {"params": {}}
                            _extract_comfy(graph, parsed)
                            for item in parsed.get("resources") or []:
                                rtype = str(item.get("type") or "").lower()
                                rname = str(item.get("name") or "").strip().lower()
                                if rtype and rname:
                                    res_lines.append(f"{rtype}:{rname}")
                    except Exception:  # noqa: BLE001
                        pass
                resources_text = "\n".join(dict.fromkeys(res_lines))
            except Exception:  # noqa: BLE001 - unreadable files are recorded as empty
                pass
            index.execute(
                "insert or replace into flags (content_id, path, mtime_ns, has_workflow, has_prompt, checked_at, resources) "
                "values (?, ?, ?, ?, ?, ?, ?)",
                (content_id, path, mtime_ns, has_workflow, has_prompt, time.time(), resources_text),
            )
            known[content_id] = (mtime_ns, resources_text)
            scanned += 1
            workflows += has_workflow
            prompts += has_prompt
            if scanned % 100 == 0:
                index.commit()
                _set_index_state(scanned=scanned)

        index.commit()
        totals = index.execute(
            "select coalesce(sum(has_workflow),0), coalesce(sum(has_prompt),0) from flags"
        ).fetchone()
        index.execute(
            "create table if not exists waxa_meta (key text primary key, value text not null)"
        )
        index.execute(
            "insert into waxa_meta (key, value) values ('flags_version', ?) "
            "on conflict(key) do update set value=excluded.value",
            (str(time.time_ns()),),
        )
        index.commit()
        _set_index_state(
            state="done",
            scanned=scanned,
            has_workflow=int(totals[0]),
            has_prompt=int(totals[1]),
            finished_at=time.time(),
        )
        try:
            waxa_assets_mv.start_background(
                _assets_db_path(),
                index_path,
                _mv_roots(),
                EXTENSION_GROUPS,
            )
        except Exception:  # noqa: BLE001 - canonical queries remain available
            pass
    except Exception as error:  # noqa: BLE001 - surfaced through the status route
        _common().log_exception("asset_index", error)
        _set_index_state(
            state="error", error="index_failed", message="索引构建失败，详情见本地日志。", finished_at=time.time()
        )
    finally:
        if index is not None:
            try:
                index.close()
            except sqlite3.Error:
                pass


def _start_index() -> bool:
    with _INDEX_LOCK:
        if _INDEX_STATE["state"] == "running":
            return False
        _INDEX_STATE.update(
            state="running", scanned=0, total=0, error=None, started_at=time.time()
        )
    thread = threading.Thread(
        target=_build_index_blocking, name="waxa-asset-index", daemon=True
    )
    thread.start()
    return True


def refresh_index_if_present() -> None:
    """Incremental top-up after a restart.

    Only runs when the user already built the index once: a missing sidecar is
    left alone, so nothing heavy happens until "has workflow" is first used.
    Unchanged files are skipped by mtime, so a normal start costs seconds.
    """
    try:
        if not os.path.exists(_assets_db_path()):
            return
        if not _index_ready():
            return
        _start_index()
    except Exception as error:  # noqa: BLE001 - never block startup
        print(f"[waxa-tools] asset index refresh skipped: {error}")


# --------------------------------------------------------------------------- routes


async def query_assets(request: web.Request) -> web.Response:
    params = {key: request.query.get(key, "") for key in request.query}
    try:
        payload = await asyncio.to_thread(_query_sync, params)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="query_failed", public="资产查询失败，请稍后重试。", status=500
        )
    if payload.get("error") == "index_missing":
        return web.json_response(payload, status=409)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def asset_stats(_request: web.Request) -> web.Response:
    try:
        payload = await asyncio.to_thread(_stats_sync)
    except Exception as error:  # noqa: BLE001 - a missing index just means no numbers
        _common().log_exception("stats", error)
        return web.json_response(
            {"error": "stats_failed", "message": "统计信息暂不可用。"}, status=200
        )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def index_start(_request: web.Request) -> web.Response:
    started = _start_index()
    status = await asyncio.to_thread(_index_status)
    return web.json_response(
        {"started": started, "status": status},
        status=202 if started else 409,
    )


async def index_status(_request: web.Request) -> web.Response:
    status = await asyncio.to_thread(_index_status)
    return web.json_response(status, headers={"Cache-Control": "no-store"})


def _durations_for_asset_ids(ids: list[str]) -> dict[str, float]:
    clean = [str(i).strip() for i in ids if str(i or "").strip()][:200]
    if not clean:
        return {}
    db_path = _assets_db_path()
    if not os.path.exists(db_path):
        return {}
    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=10)
    try:
        ph = ",".join("?" * len(clean))
        rows = con.execute(
            f"select id, job_id from assets where id in ({ph}) and job_id is not null",
            clean,
        ).fetchall()
    finally:
        con.close()
    job_ids = [str(r[1]) for r in rows if r[1]]
    dmap = _job_durations_map(job_ids)
    return {
        str(r[0]): dmap[str(r[1])]
        for r in rows
        if r[1] and str(r[1]) in dmap
    }


async def asset_durations(request: web.Request) -> web.Response:
    raw = request.query.get("ids") or ""
    ids = [part.strip() for part in raw.split(",") if part.strip()]
    data = await asyncio.to_thread(_durations_for_asset_ids, ids)
    return web.json_response({"durations": data}, headers={"Cache-Control": "no-store"})


async def asset_meta(request: web.Request) -> web.Response:
    asset_id = request.query.get("id", "")
    light = request.query.get("light") in {"1", "true"}
    try:
        payload = await asyncio.to_thread(_meta_sync, asset_id, light)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="meta_failed", public="资产详情读取失败，请稍后重试。", status=500
        )
    if payload is None:
        return web.json_response({"error": "asset_not_found"}, status=404)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def asset_tags(request: web.Request) -> web.Response:
    try:
        limit = max(1, min(500, int(request.query.get("limit") or 200)))
    except ValueError:
        limit = 200
    try:
        payload = await asyncio.to_thread(_tags_sync, limit)
    except Exception as error:  # noqa: BLE001 - autocomplete must not break the UI
        _common().log_exception("tags", error)
        return web.json_response({"tags": [], "error": "tags_unavailable"}, status=200)
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def asset_delete(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_json"}, status=400)
    asset_id = str(payload.get("id") or "")
    if not asset_id:
        return web.json_response({"error": "id_required"}, status=400)
    delete_file = bool(payload.get("delete_file"))
    try:
        result = await asyncio.to_thread(_delete_sync, asset_id, delete_file)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="delete_failed", public="删除失败，请稍后重试。", status=500
        )
    if result.get("error") == "asset_not_found":
        return web.json_response(result, status=404)
    if result.get("error") == "forbidden":
        return web.json_response(result, status=403)
    # No rescan here: the record is already gone, so a full walk of output /
    # input / temp would only make every open tab drop and reload its asset
    # list. ComfyUI's next scan settles any leftover content row.
    return web.json_response(result, headers={"Cache-Control": "no-store"})


async def asset_move(request: web.Request) -> web.Response:
    """Batch move: ``{ids: [...], folder: "relative/to/root"}``.

    One failure must not stop the others, so a partial result is a success with
    counts; the browser turns those into a toast.
    """
    try:
        payload = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    ids = payload.get("ids") if isinstance(payload, dict) else None
    if not isinstance(ids, list) or not ids:
        return web.json_response({"error": "ids_required"}, status=400)
    folder = str(payload.get("folder") or "")
    if _safe_folder(folder) is None:
        return web.json_response({"error": "invalid_folder"}, status=400)

    result = await asyncio.to_thread(
        _move_batch_sync, [str(asset_id) for asset_id in ids], folder
    )
    return web.json_response(result, headers={"Cache-Control": "no-store"})


async def asset_download(request: web.Request) -> web.Response:
    """Pack the requested assets into one zip and hand it to the browser."""
    raw = request.query.get("ids") or ""
    ids = [part for part in raw.split(",") if part]
    if not ids:
        return web.json_response({"error": "ids_required"}, status=400)
    result = await asyncio.to_thread(_zip_sync, ids[:500])
    if result.get("error"):
        status = 404 if result["error"] in {"nothing_to_pack", "asset_not_found"} else 500
        return web.json_response(result, status=status)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    response = web.FileResponse(
        result["path"],
        headers={
            "Content-Type": "application/zip",
            "Content-Disposition": f'attachment; filename="waxa-{stamp}.zip"',
            "Cache-Control": "no-store",
        },
    )
    # The file has to outlive the response, not the request: drop it a few
    # minutes later so a slow download is not truncated.
    asyncio.get_running_loop().call_later(
        300, lambda path=result["path"]: os.path.exists(path) and os.remove(path)
    )
    return response


async def asset_versions(request: web.Request) -> web.Response:
    """One asset's version strip, or many at once with ``ids=a,b,c``.

    The project editor needs a strip for every clip it draws; asking 57 times
    costs more in latency than the lookups themselves.
    """
    batch = request.query.get("ids") or ""
    if batch:
        wanted = [text.strip() for text in batch.split(",") if text.strip()][:200]
        try:
            out = await asyncio.to_thread(_versions_batch_sync, wanted)
        except Exception:  # noqa: BLE001 - one bad id must not sink the strip
            out = {asset_id: {"set": None, "versions": []} for asset_id in wanted}
        return web.json_response({"versions": out}, headers={"Cache-Control": "no-store"})

    asset_id = request.query.get("id") or ""
    if not asset_id:
        return web.json_response({"error": "id_required"}, status=400)
    try:
        payload = await asyncio.to_thread(_versions_sync, asset_id)
    except Exception as error:  # noqa: BLE001 - a strip is not worth a 500
        _common().log_exception("versions", error)
        return web.json_response({"set": None, "versions": [], "error": "versions_unavailable"})
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def asset_batch(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = None
    if not isinstance(payload, dict):
        return web.json_response({"error": "invalid_json"}, status=400)
    try:
        result, status = await asyncio.to_thread(_asset_batch_sync, payload)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="batch_failed", public="批量操作失败，请稍后重试。", status=500
        )
    return web.json_response(result, status=status, headers={"Cache-Control": "no-store"})


async def asset_duplicates(_request: web.Request) -> web.Response:
    """How many records the merge would fold in; cheap enough to poll."""
    try:
        payload = await asyncio.to_thread(_duplicates_report)
    except Exception as error:  # noqa: BLE001 - a count must not break the panel
        _common().log_exception("duplicates", error)
        return web.json_response({"groups": 0, "records": 0, "error": "duplicates_unavailable"})
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def asset_merge_duplicates(_request: web.Request) -> web.Response:
    try:
        result = await asyncio.to_thread(_merge_duplicate_records)
    except Exception as error:  # noqa: BLE001 - report, never 500 the loop
        return _common().internal_error_response(
            error, code="merge_failed", public="合并失败，请稍后重试。", status=500
        )
    if result.get("error"):
        status = 500 if result["error"] != "assets_unavailable" else 409
        return web.json_response(result, status=status)
    return web.json_response(result, headers={"Cache-Control": "no-store"})


async def asset_folders(request: web.Request) -> web.Response:
    payload = await asyncio.to_thread(
        _folders_sync,
        request.query.get("root", "output"),
        request.query.get("path", ""),
        request.query.get("all") in {"1", "true"},
    )
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


STANDALONE_PAGE = """<!doctype html>
<html lang="zh-CN" data-waxa-auth-client="1">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="waxa-version" content="__WAXA_VERSION__">
<title>Waxa 管理器</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%235b9dff' stroke-width='1.6' stroke-linejoin='round'%3E%3Crect x='1.5' y='1.5' width='5.4' height='5.4' rx='1.2'/%3E%3Crect x='9.1' y='1.5' width='5.4' height='5.4' rx='1.2'/%3E%3Crect x='1.5' y='9.1' width='5.4' height='5.4' rx='1.2'/%3E%3Crect x='9.1' y='9.1' width='5.4' height='5.4' rx='1.2'/%3E%3C/svg%3E">
<script>
(function(){try{var m=localStorage.getItem("waxa_theme_mode")||"dark";if(m==="system"){m=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";}document.documentElement.setAttribute("data-waxa-theme",m==="light"?"light":"dark");}catch(e){}})();
</script>
<link rel="stylesheet" href="/waxa/static/waxa_assets_v026.css?v=__WAXA_VERSION__">
<style>
    html, body { height: 100%; }
    :root { color-scheme: dark; }
    :root[data-waxa-theme="light"] { color-scheme: light; }
    body {
        margin: 0;
        background: #1b1b1b;
        color: #e8e8e8;
        font: 13px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
        /* Everything scrolls inside the manager; a page-level gutter would just
           shift the layout and add a second scrollbar. */
        overflow: hidden;
    }
    :root[data-waxa-theme="light"] body {
        background: #ffffff;
        color: #1d1d1f;
    }
</style>
<script src="/waxa/static/waxa_auth_client_v081.js?v=__WAXA_VERSION__"></script>
</head>
<body>
<script type="module" src="/waxa/static/waxa_assets_page_v026.js?v=__WAXA_VERSION__"></script>
</body>
</html>
"""


async def assets_page(request: web.Request) -> web.Response:
    """Serve the asset manager as a page of its own.

    Refreshing this URL only reloads this document, not ComfyUI's single page
    app, which is the difference between a sub-second reload and a full boot.
    """
    return web.Response(
        text=waxa_version.render_page(STANDALONE_PAGE),
        content_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


def _web_directory() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


async def assets_static(request: web.Request) -> web.Response:
    """Serve the page's own module and stylesheet, always revalidated.

    ``routes.static`` lets the browser hold on to the files on a heuristic, so
    a stylesheet fix could sit unread in the cache until the tab was forced to
    reload. ``no-cache`` keeps the ETag revalidation (304s stay cheap) while
    guaranteeing the next load sees the current file.
    """
    web_dir = os.path.realpath(_web_directory())
    tail = request.match_info.get("tail", "")
    target = os.path.realpath(os.path.join(web_dir, tail))
    try:
        inside = os.path.commonpath([web_dir, target]) == web_dir
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(target):
        raise web.HTTPNotFound()
    return web.FileResponse(target, headers={"Cache-Control": "no-cache"})


async def asset_scan_output(_request: web.Request) -> web.Response:
    """Trigger ComfyUI's background asset seeder for the output root."""
    try:
        from app.assets.seeder import asset_seeder
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="scan_unavailable", public="当前 ComfyUI 版本不支持后台扫描。", status=500
        )
    try:
        started = bool(asset_seeder.start(roots=("output",)))
    except Exception as error:  # noqa: BLE001
        return _common().internal_error_response(
            error, code="scan_failed", public="后台扫描启动失败，请稍后重试。", status=500
        )
    return web.json_response({"ok": True, "started": started}, headers={"Cache-Control": "no-store"})


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED or os.environ.get("WAXA_DISABLE_ROUTES") == "1":
        return
    try:
        from server import PromptServer
    except Exception as error:  # noqa: BLE001 - only reached outside ComfyUI
        print(f"[waxa-tools] asset query routes not registered: {error}")
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return
    routes = getattr(instance, "routes", None)
    if routes is None:
        return
    routes.get("/waxa/assets")(assets_page)
    routes.get("/waxa/assets/")(assets_page)
    # The page pulls its module and stylesheet from here instead of the
    # /extensions mount, so it can be loaded outside ComfyUI's app shell.
    web_dir = _web_directory()
    if os.path.isdir(web_dir):
        try:
            routes.get("/waxa/static/{tail:.*}")(assets_static)
        except Exception as error:  # noqa: BLE001 - route already mounted
            print(f"[waxa-tools] /waxa/static not mounted: {error}")
    routes.get("/waxa/assets/query")(query_assets)
    routes.get("/waxa/assets/stats")(asset_stats)
    routes.post("/waxa/assets/index")(index_start)
    routes.get("/waxa/assets/index/status")(index_status)
    routes.get("/waxa/assets/meta")(asset_meta)
    routes.get("/waxa/assets/durations")(asset_durations)
    routes.get("/waxa/assets/tags")(asset_tags)
    routes.post("/waxa/assets/delete")(asset_delete)
    routes.post("/waxa/assets/move")(asset_move)
    routes.get("/waxa/assets/download")(asset_download)
    routes.get("/waxa/assets/versions")(asset_versions)
    routes.post("/waxa/assets/batch")(asset_batch)
    routes.get("/waxa/assets/batches")(asset_batches)
    routes.get("/waxa/assets/duplicates")(asset_duplicates)
    routes.post("/waxa/assets/duplicates/merge")(asset_merge_duplicates)
    routes.post("/waxa/assets/scan")(asset_scan_output)
    routes.get("/waxa/assets/folders")(asset_folders)
    _ROUTES_REGISTERED = True
    refresh_index_if_present()


register_routes()


__all__ = ["register_routes"]
