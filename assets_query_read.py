"""Read-only asset SQL queries, row assembly and sync helpers (A2 split)."""
from __future__ import annotations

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
from typing import Any

try:
    from . import waxa_assets_mv
except ImportError:  # standalone top-level import
    import waxa_assets_mv  # type: ignore

try:
    from . import waxa_asset_batch
except ImportError:  # standalone top-level import
    import waxa_asset_batch  # type: ignore


def _common():
    try:
        from . import waxa_common
    except ImportError:  # standalone top-level import
        import waxa_common  # type: ignore
    return waxa_common


def _q():
    try:
        from . import assets_query
    except ImportError:  # standalone top-level import
        import assets_query  # type: ignore
    return assets_query


_DUPE_LOCK = threading.Lock()
_DUPE_CACHE: dict[str, Any] = {"at": 0.0, "ids": [], "groups": [], "db": ""}
_DUPE_REFRESHING = False


_DUPE_TTL = 300.0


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
    return {name: prefix for name, prefix in _q()._root_prefixes().items() if prefix}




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
        source = _q()._assets_db_path()
        index = _q()._index_path()
    except Exception:  # noqa: BLE001
        return False
    if not source or not os.path.isfile(source) or not os.path.isfile(index):
        return False
    try:
        roots = _mv_roots()
        if waxa_assets_mv.is_current(source, index, roots):
            return True
        if waxa_assets_mv.try_sync_delta(
            source, index, roots, EXTENSION_GROUPS
        ):
            return True
        waxa_assets_mv.start_background(
            source, index, roots, EXTENSION_GROUPS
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

    category = (query.get("category") or "all").strip().lower()
    if category == "style":
        category = "style_ref"
    mv_cat_expr = "json_extract(mv.user_metadata, '$.waxa_category')"
    if category == "none":
        where.append(f"({mv_cat_expr} is null or {mv_cat_expr} = '')")
    elif category and category != "all":
        where.append(f"{mv_cat_expr} = ?")
        params.append(category)

    cr = (query.get("content_rating") or "all").strip().lower()
    mv_cr_expr = "lower(coalesce(json_extract(mv.user_metadata, '$.waxa_content_rating'), ''))"
    if cr == "none":
        where.append(f"{mv_cr_expr} = ''")
    elif cr == "safe":
        where.append(f"{mv_cr_expr} = 'pg'")
    elif cr in {"pg", "r", "x", "xxx"}:
        where.append(f"{mv_cr_expr} = ?")
        params.append(cr)

    color_spec = (query.get("color") or "").strip().lower()
    if color_spec:
        try:
            from . import waxa_colors
        except ImportError:
            import waxa_colors  # type: ignore

        try:
            acc = float(query.get("color_accuracy") or 70)
        except (TypeError, ValueError):
            acc = 70.0
        max_de = waxa_colors.accuracy_to_delta_e(acc)
        if color_spec in {"achromatic", "gray", "grayscale", "bw"}:
            max_chroma = max(6.0, max_de * 0.55)
            where.append(
                "(select coalesce(sum(ac_c.ratio), 0) from asset_colors ac_c "
                "where ac_c.content_id = mv.content_id and ac_c.chroma <= ?) >= 0.55"
            )
            params.append(max_chroma)
        else:
            rgb = waxa_colors.hex_to_rgb(color_spec)
            if rgb is not None:
                l0, a0, b0 = waxa_colors.rgb_to_lab(*rgb)
                d = max_de
                d2 = d * d
                min_ratio = 0.08 if acc >= 50 else 0.05
                where.append(
                    "exists (select 1 from asset_colors ac_c "
                    "where ac_c.content_id = mv.content_id "
                    "and ac_c.l between ? and ? "
                    "and ac_c.a between ? and ? "
                    "and ac_c.b between ? and ? "
                    "and ac_c.ratio >= ? "
                    "and ((ac_c.l - ?)*(ac_c.l - ?) + (ac_c.a - ?)*(ac_c.a - ?) + (ac_c.b - ?)*(ac_c.b - ?)) <= ?)"
                )
                params.extend([
                    l0 - d, l0 + d,
                    a0 - d, a0 + d,
                    b0 - d, b0 + d,
                    min_ratio,
                    l0, l0, a0, a0, b0, b0,
                    d2,
                ])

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




def _refresh_dupe_cache_bg(db_path: str, cached: dict[str, Any]) -> None:
    global _DUPE_REFRESHING
    try:
        with _DUPE_CALC_LOCK:
            _compute_duplicate_groups(db_path, cached)
    finally:
        with _DUPE_LOCK:
            _DUPE_REFRESHING = False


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
    global _DUPE_REFRESHING
    db_path = _q()._assets_db_path()
    if not os.path.exists(db_path):
        return []
    now = time.time()
    need_bg = False
    with _DUPE_LOCK:
        cached = dict(_DUPE_CACHE)
        if cached["db"] == db_path and cached["at"] > 0.0:
            if now - cached["at"] < _DUPE_TTL:
                return cached["groups"]
            # Stale-while-revalidate: never stall an HTTP request on a 187k-row
            # duplicate scan once we already have a warm snapshot.
            if not _DUPE_REFRESHING:
                _DUPE_REFRESHING = True
                need_bg = True
            if need_bg:
                t = threading.Thread(
                    target=_refresh_dupe_cache_bg,
                    args=(db_path, cached),
                    name="waxa-dupe-refresh",
                    daemon=True,
                )
                t.start()
            return cached["groups"]

    with _DUPE_CALC_LOCK:
        now = time.time()
        with _DUPE_LOCK:
            cached = dict(_DUPE_CACHE)
        if cached["db"] == db_path and cached["at"] > 0.0 and now - cached["at"] < _DUPE_TTL:
            return cached["groups"]
        return _compute_duplicate_groups(db_path, cached)




def _compute_duplicate_groups(db_path: str, cached: dict[str, Any]) -> list[dict[str, Any]]:

    groups: list[dict[str, Any]] = []
    try:
        con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
        try:
            # Two shapes of the same problem: one path with several contents,
            # and one content registered by several assets. Run as a single-pass
            # CTE instead of chunked `where lower(ac.path) in (...)` loops so
            # SQLite scans `asset_contents` once instead of N/500 times.
            rows = con.execute(
                """
                with dup_paths(lp) as (
                    select lower(path) from asset_contents
                     where path is not null and path != ''
                     group by lower(path) having count(*) > 1
                    union
                    select lower(ac.path) from assets a
                      join asset_contents ac on ac.id = a.content_id
                     where ac.path is not null and ac.path != ''
                       and a.content_id in (
                           select content_id from assets
                            group by content_id having count(*) > 1
                       )
                )
                select a.id, ac.path, a.created_at, a.user_metadata, coalesce(ac.is_missing, 0)
                  from assets a
                  join asset_contents ac on ac.id = a.content_id
                 where lower(ac.path) in (select lp from dup_paths)
                """
            ).fetchall()
            if rows:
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


def _prune_dupe_cache(removed_ids: set[str] | list[str]) -> None:
    """Prune deleted asset IDs from the warm duplicate cache in-place.

    Keeps the cache warm so the grid reload immediately after archiving does
    not trigger a cold duplicate scan.
    """
    removed = set(removed_ids or ())
    if not removed:
        return
    with _DUPE_LOCK:
        if not _DUPE_CACHE.get("at"):
            return
        new_groups: list[dict[str, Any]] = []
        for g in _DUPE_CACHE.get("groups") or []:
            keeper = g.get("keeper")
            losers = [lid for lid in (g.get("losers") or []) if lid not in removed]
            if keeper in removed:
                if len(losers) >= 2:
                    new_groups.append({
                        "path": g.get("path"),
                        "keeper": losers[0],
                        "losers": losers[1:],
                    })
            elif losers:
                new_groups.append({
                    "path": g.get("path"),
                    "keeper": keeper,
                    "losers": losers,
                })
        _DUPE_CACHE["groups"] = new_groups
        _DUPE_CACHE["ids"] = [
            lid for g in new_groups for lid in g.get("losers", [])
        ]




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
    db_path = _q()._assets_db_path()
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

    prefixes = _q()._root_prefixes()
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

    category = (query.get("category") or "all").strip().lower()
    if category == "style":
        category = "style_ref"
    cat_expr = "json_extract(a.user_metadata, '$.waxa_category')"
    if category == "none":
        where.append(f"({cat_expr} is null or {cat_expr} = '')")
    elif category and category != "all":
        where.append(f"{cat_expr} = ?")
        params.append(category)

    cr = (query.get("content_rating") or "all").strip().lower()
    cr_expr = "lower(coalesce(json_extract(a.user_metadata, '$.waxa_content_rating'), ''))"
    if cr == "none":
        where.append(f"{cr_expr} = ''")
    elif cr == "safe":
        where.append(f"{cr_expr} = 'pg'")
    elif cr in {"pg", "r", "x", "xxx"}:
        where.append(f"{cr_expr} = ?")
        params.append(cr)

    color_spec = (query.get("color") or "").strip().lower()
    if color_spec:
        try:
            from . import waxa_colors
        except ImportError:
            import waxa_colors  # type: ignore

        try:
            acc = float(query.get("color_accuracy") or 70)
        except (TypeError, ValueError):
            acc = 70.0
        matched_cids = waxa_colors.matching_content_ids(_q()._index_path(), color_spec, acc)
        if matched_cids is not None:
            if not matched_cids:
                where.append("1 = 0")
            else:
                # Cap inline list for canonical fallback safety
                subset = matched_cids[:2000]
                where.append("a.content_id in (" + ",".join("?" * len(subset)) + ")")
                params.extend(subset)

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
    db_path = _q()._assets_db_path()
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
    db_path = _q()._assets_db_path()
    if not os.path.exists(db_path):
        raise RuntimeError("asset database not found")

    if _mv_usable():
        con = sqlite3.connect(
            _readonly_uri(db_path), uri=True, timeout=15, check_same_thread=False
        )
        try:
            con.execute(
                "attach database ? as waxa", (_readonly_uri(_q()._index_path()),)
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
    db_path = _q()._assets_db_path()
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
    # Inclusion scope for the project/episode asset browser: when present the
    # grid is restricted to assets referenced by that project/episode instead
    # of the whole library.
    scope_project_id = str(query.get("scope_project_id") or "").strip()[:128]
    scope_episode_id = str(query.get("scope_episode_id") or "").strip()[:128]
    scope_include_public = query.get("scope_include_public") in {"1", "true", "yes"}
    index_path = _q()._index_path()
    has_index = _q()._index_ready()
    want_workflow = query.get("has_workflow") in {"1", "true"}
    want_prompt = query.get("has_prompt") in {"1", "true"}
    want_resource = (query.get("resource") or "").strip().lower()
    want_resource_type = (query.get("resource_type") or "").strip().lower()
    if (want_workflow or want_prompt or want_resource) and not has_index:
        return {"error": "index_missing", "index": dict(_q()._INDEX_STATE)}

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
                _q()._start_index()
                return {"error": "index_missing", "index": dict(_q()._INDEX_STATE)}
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
        if scope_project_id:
            scoped_ids: list[str] = []
            try:
                try:
                    from . import studio_db
                except ImportError:
                    import studio_db  # type: ignore
                scoped_ids = studio_db.scoped_asset_ids(
                    scope_project_id,
                    scope_episode_id,
                    include_public=scope_include_public,
                )
            except Exception as error:  # noqa: BLE001 - never break browsing
                print(f"[waxa] asset scope lookup failed: {error}")
            # An explicit scope with zero members must return an empty grid,
            # not silently fall back to the whole library.
            try:
                con.execute(
                    "create temp table if not exists waxa_scoped_assets "
                    "(asset_id text primary key)"
                )
                con.execute("delete from temp.waxa_scoped_assets")
                con.executemany(
                    "insert or ignore into waxa_scoped_assets (asset_id) values (?)",
                    [(asset_id,) for asset_id in dict.fromkeys(scoped_ids)],
                )
                id_column = "mv.asset_id" if use_mv else "a.id"
                where.append(
                    "exists (select 1 from temp.waxa_scoped_assets x "
                    f"where x.asset_id = {id_column})"
                )
            except sqlite3.Error:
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
    index_path = _q()._index_path()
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
        "category": str(metadata.get("waxa_category") or ""),
        "content_rating": str(metadata.get("waxa_content_rating") or ""),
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
    db_path = _q()._assets_db_path()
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
    db_path = _q()._assets_db_path()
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
    for name, prefix in _q()._root_prefixes().items():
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

# Panel / note nodes hold role instructions or sticky comments, not the prompt.
_NOTE_CLASSES = {"Text Multiline", "PrimitiveNode", "Note"}

_SAMPLER_CLASSES = {
    "KSampler",
    "KSamplerAdvanced",
    "SamplerCustom",
    "SamplerCustomAdvanced",
}

# Closed reasoning traces some enhancers splice into the saved prompt.
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.I | re.S)


def _strip_reasoning(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = _THINK_RE.sub("", text).strip()
    return cleaned or None
_USER_SLOTS = {
    "prompt", "user", "input", "query", "idea", "words", "message",
    "b", "content", "text",
}


def _role_parts(operands: list[tuple[str, str]]) -> list[str]:
    """Keep user-role operands when any is present; otherwise keep all."""
    user = [text for key, text in operands if key in _USER_SLOTS and text]
    if user:
        return user
    return [text for _, text in operands if text]


def _link_target(value: Any) -> str | None:
    if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], (str, int)):
        return str(value[0])
    return None


def _link_node(graph: dict[str, Any], value: Any) -> dict[str, Any] | None:
    target = _link_target(value)
    node = graph.get(target) if target else None
    return node if isinstance(node, dict) else None




def _truthy(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
    return None


def _is_switch(inputs: dict[str, Any]) -> bool:
    return "switch" in inputs and ("on_true" in inputs or "on_false" in inputs)


def _scalar(graph: dict[str, Any], value: Any, depth: int = 0) -> Any:
    """Resolve a literal, following links through primitive-like nodes."""
    if depth > 24:
        return None
    target = _link_target(value)
    if target is None:
        return value
    node = graph.get(target)
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs") or {}
    if _is_switch(inputs):
        enabled = _truthy(_scalar(graph, inputs.get("switch"), depth + 1))
        chosen = inputs.get("on_true" if enabled else "on_false")
        return _scalar(graph, chosen, depth + 1) if chosen is not None else None
    for key in ("value", "int", "float", "string", "seed", "noise_seed",
                "steps", "text", "source", "input", "number", "boolean"):
        if key in inputs:
            return _scalar(graph, inputs[key], depth + 1)
    if len(inputs) == 1:
        return _scalar(graph, next(iter(inputs.values())), depth + 1)
    return None


def _resolve(graph: dict[str, Any], value: Any, depth: int = 0) -> Any:
    """Follow a link to a scalar literal (seed/weight/width/...)."""
    resolved = _scalar(graph, value, depth)
    if resolved is not None:
        return resolved
    target = _link_target(value)
    node = graph.get(target) if target else None
    if isinstance(node, dict):
        widgets = node.get("widgets_values")
        if isinstance(widgets, (list, tuple)) and widgets:
            if not isinstance(widgets[0], (list, tuple, dict)):
                return widgets[0]
    return value


def _collect_text(graph: dict[str, Any], value: Any,
                  seen: set[str] | None = None, depth: int = 0) -> str:
    """Follow conditioning / string links back to the stored prompt text.

    Modern graphs route the encoder through primitives, switches, preview
    nodes and JoinStringMulti helpers, so a single encoder widget lookup misses
    most of the prompt.  Only nodes on the sampler chain are walked here;
    orphan system-role panels left on the canvas never enter this path.
    """
    if depth > 40:
        return ""
    if isinstance(value, str):
        return value.strip()
    seen = seen if seen is not None else set()
    target = _link_target(value)
    if target is None or target in seen:
        return ""
    seen.add(target)
    try:
        node = graph.get(target)
        if not isinstance(node, dict):
            return ""
        inputs = node.get("inputs") or {}
        cls = str(node.get("class_type") or "")

        if _is_switch(inputs):
            enabled = _truthy(_scalar(graph, inputs.get("switch")))
            chosen = inputs.get("on_true" if enabled else "on_false")
            return _collect_text(graph, chosen, seen, depth + 1) if chosen is not None else ""

        string_keys = [k for k in inputs if re.fullmatch(r"string_\d+", k)]
        if cls == "JoinStringMulti" or string_keys:
            indices = sorted(
                int(re.fullmatch(r"string_(\d+)", k).group(1)) for k in string_keys
            )
            parts = [
                _collect_text(graph, inputs[f"string_{i}"], seen, depth + 1)
                for i in indices
            ]
            delimiter = _scalar(graph, inputs.get("delimiter", ""))
            delimiter = delimiter if isinstance(delimiter, str) else ""
            return delimiter.join(piece for piece in parts if piece)

        any_keys = sorted(k for k in inputs if re.fullmatch(r"any_\d+", k))
        if any_keys:
            parts = [_collect_text(graph, inputs[k], seen, depth + 1) for k in any_keys]
            return " ".join(part for part in parts if part)

        if cls in {"JoinStrings", "StringConcatenate", "MergeString", "CR Text Concatenate"}:
            role_keys = {
                "string_a": "a", "string_b": "b",
                "string1": "1", "string2": "2",
                "string_1": "1", "string_2": "2",
                "input1": "1", "input2": "2",
                "text1": "1", "text2": "2",
                "text_a": "a", "text_b": "b",
            }
            operands = [
                (role, _collect_text(graph, inputs[key], seen, depth + 1))
                for key, role in role_keys.items() if key in inputs
            ]
            return " ".join(_role_parts(operands))

        if cls.startswith("StringFormat") or "f_string" in inputs:
            operands = []
            for key, item in inputs.items():
                if key in {"f_string", "format"}:
                    continue
                name = key[7:] if key.startswith("values.") else key
                operands.append((name, _collect_text(graph, item, seen, depth + 1)))
            if any(name in _USER_SLOTS for name, _ in operands):
                return "\n".join(_role_parts(operands))
            template = _collect_text(
                graph, inputs.get("f_string", inputs.get("format", "")), seen, depth + 1
            )
            values: dict[str, str] = {name: text for name, text in operands}

            def replace(match: re.Match[str]) -> str:
                return values.get(match.group(1).strip(), match.group(0))

            return re.sub(r"\{([^{}]+)\}", replace, template)

        if cls == "PreviewAny" or ("source" in inputs and len(inputs) <= 2):
            return _collect_text(graph, inputs["source"], seen, depth + 1)

        if cls == "MOSSImageLayoutPrompt":
            return _collect_text(graph, inputs.get("prompt"), seen, depth + 1)

        if cls in {"Reroute", "SetNode", "GetNode"}:
            for key in ("source", "input", "value"):
                if key in inputs:
                    return _collect_text(graph, inputs[key], seen, depth + 1)
            if len(inputs) == 1:
                return _collect_text(graph, next(iter(inputs.values())), seen, depth + 1)
            return ""

        pieces: list[str] = []
        text_keys = (
            "text", "text_g", "text_l", "prompt", "positive", "value", "string",
            "t5xxl", "clip_l", "populated_text", "wildcard_text", "instruction",
            "t5", "positive_prompt", "text_c", "text_0", "result", "text_positive",
            "text_negative", "description",
        )
        for key in text_keys:
            if key in inputs:
                piece = _collect_text(graph, inputs[key], seen, depth + 1)
                if piece and piece not in pieces:
                    pieces.append(piece)
        return "\n".join(piece for piece in pieces if piece)
    finally:
        seen.discard(target)


def _node_text(graph: dict[str, Any], node: dict[str, Any] | None) -> str | None:
    if not node:
        return None
    inputs = node.get("inputs") or {}
    for key in ("text", "text_g", "text_l", "prompt", "positive", "value"):
        if key in inputs:
            text = _collect_text(graph, inputs[key])
            if text:
                return text
    return None


def _is_sampler(node: dict[str, Any]) -> bool:
    cls = str(node.get("class_type") or "")
    if cls in _SAMPLER_CLASSES:
        return True
    low = cls.lower()
    # KSamplerSelect only picks a sampler name and carries no conditioning.
    return "ksampler" in low and "select" not in low


def _closure_ids(graph: dict[str, Any], link: Any, seen: set[str], depth: int = 0) -> None:
    """Collect every node id reachable backward from a conditioning link."""
    if depth > 24:
        return
    target = _link_target(link)
    if target is None or target in seen:
        return
    seen.add(target)
    node = graph.get(target)
    if not isinstance(node, dict):
        return
    for item in (node.get("inputs") or {}).values():
        if isinstance(item, list):
            _closure_ids(graph, item, seen, depth + 1)


def _conditioning_text(graph: dict[str, Any], link: Any, negative: bool = False) -> str:
    """Resolve a conditioning link, preferring the encoder's negative slot."""
    node = _link_node(graph, link)
    if negative and node is not None:
        inputs = node.get("inputs") or {}
        for key in ("negative_prompt", "negative", "text_l", "negative_text"):
            if key in inputs:
                text = _collect_text(graph, inputs[key])
                if text:
                    return text
    return _collect_text(graph, link)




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
    sampler = next((n for n in nodes if _is_sampler(n)), None)
    if sampler:
        inputs = sampler.get("inputs") or {}
        positive_link = inputs.get("positive")
        negative_link = inputs.get("negative")
        # SamplerCustomAdvanced hangs the conditioning off a CFGGuider instead of
        # carrying positive/negative on the sampler node itself.
        guider = _link_node(graph, inputs.get("guider"))
        if guider is not None:
            guider_inputs = guider.get("inputs") or {}
            positive_link = positive_link if positive_link is not None else guider_inputs.get("positive")
            negative_link = negative_link if negative_link is not None else guider_inputs.get("negative")
            # BasicGuider hangs a single conditioning line instead of positive/negative.
            if positive_link is None and guider_inputs.get("conditioning") is not None:
                positive_link = guider_inputs.get("conditioning")
        positive_target = _link_target(positive_link)
        negative_target = _link_target(negative_link)
        positive = _collect_text(graph, positive_link)
        # A shared encoder wired to both positive and negative must not hand
        # its positive words back as the negative prompt. An encoder that
        # exposes a dedicated negative slot (e.g. prompt + negative_prompt)
        # is not a shared one, even when both links land on the same node.
        shared = False
        if positive_target is not None and positive_target == negative_target:
            neg_node = _link_node(graph, negative_link)
            neg_inputs = neg_node.get("inputs") or {}
            shared = not any(
                key in neg_inputs for key in ("negative_prompt", "negative", "text_l", "negative_text")
            )
        negative = "" if shared else _conditioning_text(graph, negative_link, negative=True)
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
            if not isinstance(value, str):
                # SamplerCustomAdvanced hangs the sampler picker off a link.
                picker = _link_node(graph, inputs.get("sampler"))
                if picker is not None:
                    value = _resolve(graph, (picker.get("inputs") or {}).get(key))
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
        # Fallback only trusts text on the sampler chain. System-role panels
        # left orphaned on the canvas (enhancer leftovers) are not reachable
        # from the conditioning and must not win the longest-text guess.
        closure: set[str] | None = None
        if sampler is not None:
            closure = set()
            sampler_inputs = sampler.get("inputs") or {}
            _closure_ids(graph, sampler_inputs.get("positive"), closure)
            _closure_ids(graph, sampler_inputs.get("negative"), closure)
        texts = []
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            cls = node.get("class_type")
            if cls not in _TEXT_CLASSES or cls in _NOTE_CLASSES:
                continue
            if closure is not None and str(node_id) not in closure:
                continue
            text = _node_text(graph, node)
            if text:
                texts.append(text)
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




def _extract_comment_json(raw_comment: str, meta: dict[str, Any]) -> None:
    """Extract generation metadata from a JSON ``comment`` tag (e.g. tela MP4 outputs)."""
    try:
        data = json.loads(raw_comment)
    except ValueError:
        return
    if not isinstance(data, dict):
        return

    if not meta.get("raw_parameters"):
        meta["raw_parameters"] = raw_comment

    if not meta.get("prompt") and isinstance(data.get("prompt"), str) and data["prompt"].strip():
        meta["prompt"] = data["prompt"].strip()
    if (
        not meta.get("negative_prompt")
        and isinstance(data.get("negative_prompt"), str)
        and data["negative_prompt"].strip()
    ):
        meta["negative_prompt"] = data["negative_prompt"].strip()

    resources = list(meta.get("resources") or [])
    seen_res = {(r.get("type"), r.get("name")) for r in resources if isinstance(r, dict)}
    model_name = data.get("model")
    if isinstance(model_name, str) and model_name.strip():
        key = ("checkpoint", model_name.strip())
        if key not in seen_res:
            resources.append({"type": "checkpoint", "name": model_name.strip()})
            seen_res.add(key)
    for lora in data.get("loras") or []:
        if isinstance(lora, str) and lora.strip():
            key = ("lora", lora.strip())
            if key not in seen_res:
                resources.append({"type": "lora", "name": lora.strip()})
                seen_res.add(key)
        elif isinstance(lora, dict) and isinstance(lora.get("name"), str) and lora["name"].strip():
            name = lora["name"].strip()
            key = ("lora", name)
            if key not in seen_res:
                entry: dict[str, Any] = {"type": "lora", "name": name}
                w = _as_float(lora.get("weight", lora.get("strength")))
                if w is not None:
                    entry["weight"] = w
                resources.append(entry)
                seen_res.add(key)
    meta["resources"] = resources

    params = meta.setdefault("params", {})
    for key in ("seed", "steps", "frames", "width", "height"):
        if params.get(key) is None and data.get(key) is not None:
            try:
                params[key] = int(data[key])
            except (TypeError, ValueError):
                pass
    if params.get("cfg") is None and data.get("cfg") is not None:
        cfg_val = _as_float(data.get("cfg"))
        if cfg_val is not None:
            params["cfg"] = cfg_val

    options = data.get("options")
    if isinstance(options, list):
        for opt in options:
            if not isinstance(opt, str):
                continue
            if opt.startswith("preset="):
                preset = opt.split("=", 1)[1].strip()
                if preset and not params.get("sampler_name"):
                    params["sampler_name"] = preset
                if params.get("steps") is None:
                    m_steps = re.search(r"(\d+)\s*step", preset, re.IGNORECASE)
                    if m_steps:
                        params["steps"] = int(m_steps.group(1))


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

    comment_raw = tags.get("comment")
    if isinstance(comment_raw, str) and comment_raw.strip().startswith("{"):
        try:
            _extract_comment_json(comment_raw, meta)
        except Exception:  # noqa: BLE001 - malformed comment must not 500
            pass

    meta["prompt"] = _strip_reasoning(meta.get("prompt"))
    meta["negative_prompt"] = _strip_reasoning(meta.get("negative_prompt"))
    return meta




def _media_root_for(path: str) -> str | None:
    """Return the media root a file belongs to, or ``None`` when outside them."""
    target = os.path.abspath(path)
    for prefix in _q()._root_prefixes().values():
        base = os.path.abspath(prefix)
        if not base:
            continue
        try:
            if os.path.commonpath([base, target]) == base:
                return base
        except ValueError:  # different drives
            continue
    return None




def _same_path_siblings(
    con: sqlite3.Connection,
    paths: list[str],
) -> list[tuple[str, str]]:
    """Find all asset (id, content_id) rows pointing at any of ``paths``.

    Uses the partial index ``uq_asset_contents_path_live (path) WHERE is_missing=0``
    plus the warm in-memory ``_DUPE_CACHE`` instead of ``where lower(ac.path) = lower(?)``,
    which would otherwise full-scan 187k rows (~3s per asset!).
    """
    clean_paths = list(dict.fromkeys(p for p in paths if p))
    if not clean_paths:
        return []
    found: dict[str, str] = {}
    for offset in range(0, len(clean_paths), 400):
        chunk = clean_paths[offset : offset + 400]
        ph = ",".join("?" * len(chunk))
        for aid, cid in con.execute(
            f"select a.id, a.content_id from asset_contents ac "
            f"join assets a on a.content_id = ac.id "
            f"where ac.is_missing = 0 and ac.path in ({ph})",
            chunk,
        ).fetchall():
            found[str(aid)] = str(cid or "")

    # Also include any case-variant or missing-content duplicate siblings
    # already known in _DUPE_CACHE (0.1 ms in-memory lookup).
    lower_set = {p.lower() for p in clean_paths}
    cached_ids: list[str] = []
    with _DUPE_LOCK:
        groups = list(_DUPE_CACHE.get("groups") or [])
    for g in groups:
        gp = str(g.get("path") or "").lower()
        if gp and gp in lower_set:
            if g.get("keeper"):
                cached_ids.append(str(g["keeper"]))
            for lid in g.get("losers") or []:
                cached_ids.append(str(lid))
    extra_ids = [aid for aid in dict.fromkeys(cached_ids) if aid not in found]
    for offset in range(0, len(extra_ids), 400):
        chunk = extra_ids[offset : offset + 400]
        ph = ",".join("?" * len(chunk))
        for aid, cid in con.execute(
            f"select id, content_id from assets where id in ({ph})",
            chunk,
        ).fetchall():
            found[str(aid)] = str(cid or "")
    return list(found.items())


def _delete_sync(asset_id: str, delete_file: bool) -> dict[str, Any]:
    """Delete an asset record, optionally removing the file from disk too.

    The file is only unlinked when no other asset record still points at the
    same content and the path lives inside output/input/temp. The core API only
    drops the reference, so this is the explicit "delete from disk" path.
    """
    if not asset_id:
        return {"error": "asset_not_found"}
    db_path = _q()._assets_db_path()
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
        same_file: list[tuple[str, str]] = (
            _same_path_siblings(con, [row[1]]) if row and row[1] else []
        )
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
        con = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("PRAGMA foreign_keys=ON")
        try:
            con.execute("BEGIN IMMEDIATE")
            ph = ",".join("?" * len(targets))
            con.execute(f"delete from asset_tags where asset_id in ({ph})", targets)
            cur = con.execute(f"delete from assets where id in ({ph})", targets)
            removed = cur.rowcount or 0
            # Keep live asset_contents rows when archiving (delete_file=False)
            # to match ComfyUI's own delete_asset_reference semantics: both
            # ComfyUI's seeder and waxa_output_watcher treat a live
            # asset_contents row with 0 assets as intentionally archived and
            # skip re-indexing it. Only drop orphaned asset_contents when
            # deleting the file from disk.
            if delete_file:
                for cid in content_ids:
                    if cid:
                        still = con.execute("select 1 from assets where content_id = ? limit 1", (cid,)).fetchone()
                        if not still:
                            con.execute("delete from asset_contents where id = ?", (cid,))
            con.execute("COMMIT")
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    result: dict[str, Any] = {
        "deleted": True,
        "file_removed": False,
        "path": path,
        "records_removed": removed,
    }
    _prune_dupe_cache(targets)
    try:
        index_path = _q()._index_path()
        if index_path and os.path.exists(index_path):
            waxa_assets_mv.delete_mv_rows(db_path, index_path, targets)
    except Exception:  # noqa: BLE001
        pass
    if not delete_file or not path:
        return result
    if _media_root_for(path) is None:
        result["reason"] = "outside_media_roots"
        return result

    con = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
    try:
        remaining = con.execute(
            "select count(*) from asset_contents ac join assets a "
            "on a.content_id = ac.id where ac.is_missing = 0 and ac.path = ?",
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
        index_path = _q()._index_path()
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


def _batch_delete_sync(ids: list[str], delete_file: bool) -> dict[str, Any]:
    """Archive or delete up to 500 assets in ONE atomic SQLite transaction.

    Replaces the N-iteration loop that ran a 3s full-table scan and a separate
    write transaction per asset (which timed out at ~10 items).
    """
    clean_ids = list(
        dict.fromkeys(str(v).strip() for v in (ids or []) if str(v or "").strip())
    )[:500]
    if not clean_ids:
        return {"ok": False, "error": "ids_required"}
    db_path = _q()._assets_db_path()
    if not db_path or not os.path.exists(db_path):
        return {"ok": False, "error": "asset_database_unavailable"}

    requested_info: dict[str, tuple[str, str]] = {}
    all_targets: list[str] = []
    all_content_ids: set[str] = set()
    failed: list[dict[str, Any]] = []

    con = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    try:
        con.execute("BEGIN IMMEDIATE")
        for offset in range(0, len(clean_ids), 400):
            chunk = clean_ids[offset : offset + 400]
            ph = ",".join("?" * len(chunk))
            for aid, cid, path in con.execute(
                f"select a.id, a.content_id, ac.path from assets a "
                f"join asset_contents ac on ac.id = a.content_id "
                f"where a.id in ({ph})",
                chunk,
            ).fetchall():
                requested_info[str(aid)] = (str(cid or ""), str(path or ""))

        found_ids: list[str] = []
        for aid in clean_ids:
            if aid not in requested_info:
                failed.append({"id": aid, "error": "asset_not_found"})
            else:
                found_ids.append(aid)

        if found_ids:
            paths = [requested_info[aid][1] for aid in found_ids if requested_info[aid][1]]
            siblings = _same_path_siblings(con, paths)
            target_set: dict[str, None] = {aid: None for aid in found_ids}
            for aid in found_ids:
                cid = requested_info[aid][0]
                if cid:
                    all_content_ids.add(cid)
            for sid, scid in siblings:
                target_set[sid] = None
                if scid:
                    all_content_ids.add(scid)
            all_targets = list(target_set.keys())

            for offset in range(0, len(all_targets), 400):
                chunk = all_targets[offset : offset + 400]
                ph = ",".join("?" * len(chunk))
                con.execute(f"delete from asset_tags where asset_id in ({ph})", chunk)
                con.execute(f"delete from assets where id in ({ph})", chunk)

            # Preserve live asset_contents when archiving (delete_file=False)
            # so neither ComfyUI's seeder nor waxa_output_watcher re-imports
            # the archived files back into the library.
            if delete_file:
                cids_list = list(all_content_ids)
                still_used: set[str] = set()
                for offset in range(0, len(cids_list), 400):
                    chunk = cids_list[offset : offset + 400]
                    ph = ",".join("?" * len(chunk))
                    for (cid,) in con.execute(
                        f"select distinct content_id from assets where content_id in ({ph})",
                        chunk,
                    ).fetchall():
                        still_used.add(str(cid))
                orphan_cids = [cid for cid in cids_list if cid not in still_used]
                for offset in range(0, len(orphan_cids), 400):
                    chunk = orphan_cids[offset : offset + 400]
                    ph = ",".join("?" * len(chunk))
                    con.execute(f"delete from asset_contents where id in ({ph})", chunk)

        con.execute("COMMIT")
    except Exception as error:
        if con.in_transaction:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        _common().log_exception("batch_delete", error)
        return {"ok": False, "error": "batch_delete_failed", "message": "批量归档失败，请稍后重试。"}
    finally:
        con.close()

    if all_targets:
        _prune_dupe_cache(all_targets)
        try:
            index_path = _q()._index_path()
            if index_path and os.path.exists(index_path):
                waxa_assets_mv.delete_mv_rows(db_path, index_path, all_targets)
        except Exception:  # noqa: BLE001
            pass

    files_removed = 0
    shared = 0
    if delete_file and found_ids:
        unique_paths = list(
            dict.fromkeys(requested_info[aid][1] for aid in found_ids if requested_info[aid][1])
        )
        still_referenced_paths: set[str] = set()
        if unique_paths:
            rcon = sqlite3.connect(_readonly_uri(db_path), uri=True, timeout=15)
            try:
                for offset in range(0, len(unique_paths), 400):
                    chunk = unique_paths[offset : offset + 400]
                    ph = ",".join("?" * len(chunk))
                    for (p,) in rcon.execute(
                        f"select distinct ac.path from asset_contents ac "
                        f"join assets a on a.content_id = ac.id "
                        f"where ac.is_missing = 0 and ac.path in ({ph})",
                        chunk,
                    ).fetchall():
                        still_referenced_paths.add(str(p))
            finally:
                rcon.close()

        unlinked_paths: set[str] = set()
        for p in unique_paths:
            if _media_root_for(p) is None or p in still_referenced_paths:
                continue
            try:
                if os.path.isfile(p):
                    os.remove(p)
                    unlinked_paths.add(p)
            except OSError as error:
                _common().log_exception("unlink", error)

        for aid in found_ids:
            p = requested_info[aid][1]
            if p and p in unlinked_paths:
                files_removed += 1
            else:
                shared += 1

        if all_content_ids:
            try:
                index_path = _q()._index_path()
                if index_path and os.path.exists(index_path):
                    icon = sqlite3.connect(index_path, timeout=15)
                    try:
                        cids_list = list(all_content_ids)
                        for offset in range(0, len(cids_list), 400):
                            chunk = cids_list[offset : offset + 400]
                            ph = ",".join("?" * len(chunk))
                            icon.execute(f"delete from flags where content_id in ({ph})", chunk)
                        icon.commit()
                    finally:
                        icon.close()
            except Exception:  # noqa: BLE001
                pass

    return {
        "ok": True,
        "deleted": found_ids,
        "deleted_count": len(found_ids),
        "failed": failed,
        "failed_count": len(failed),
        "shared_count": shared,
        "files_removed": files_removed,
    }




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

    db_path = _q()._assets_db_path()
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
    prefix = _q()._root_prefixes().get(source)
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

    db_path = _q()._assets_db_path()
    if not db_path or not os.path.exists(db_path):
        return {"ok": False, "error": "asset_database_unavailable"}, 409
    action = str(payload.get("action") or "").strip().lower()
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        return {"ok": False, "error": "ids_required"}, 400
    ids = [str(value) for value in ids][:500]
    if action in {"rate", "rating"}:
        result = waxa_asset_batch.batch_rate(
            db_path, ids, payload.get("rating", payload.get("value", 0))
        )
    elif action in {"tag_add", "tags_add", "add_tags"}:
        result = waxa_asset_batch.batch_tags(
            db_path, ids, payload.get("tags") or [], remove=False
        )
    elif action in {"tag_remove", "tags_remove", "remove_tags"}:
        result = waxa_asset_batch.batch_tags(
            db_path, ids, payload.get("tags") or [], remove=True
        )
    elif action in {"category", "set_category"}:
        result = waxa_asset_batch.batch_category(
            db_path, ids, payload.get("category") or ""
        )
    elif action in {"content_rating", "set_content_rating"}:
        result = waxa_asset_batch.batch_content_rating(
            db_path, ids, payload.get("content_rating") if "content_rating" in payload else (payload.get("value") or "")
        )
    elif action in {"delete", "archive", "delete_file"}:
        delete_file = bool(payload.get("delete_file")) or action == "delete_file"
        result = _batch_delete_sync(ids, delete_file)
    else:
        return {"ok": False, "error": "unknown_action"}, 400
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
    db_path = _q()._assets_db_path()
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
    db_path = _q()._assets_db_path()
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
    prefixes = _q()._root_prefixes()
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




def _durations_for_asset_ids(ids: list[str]) -> dict[str, float]:
    clean = [str(i).strip() for i in ids if str(i or "").strip()][:200]
    if not clean:
        return {}
    db_path = _q()._assets_db_path()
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


