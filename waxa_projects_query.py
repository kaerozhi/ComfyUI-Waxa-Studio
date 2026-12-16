"""Lightweight project summaries and change fingerprints.

Project pages poll while a user edits in another tab or while a ComfyUI node
attaches output.  Returning the whole project (shots, assets, documents and
resolved media) for every poll made a read-only refresh look like a burst of
database writes and moved megabytes through JSON.  This module exposes a small
summary plus an exact revision marker maintained by SQLite triggers.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Any


def _json_list(raw: Any) -> list[Any]:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def library_marker() -> str:
    """Fingerprint ComfyUI's asset database without opening it.

    Project detail resolves media and library versions from that database, so a
    title/tag/version edit there must also invalidate an open project summary.
    The WAL file is included because recent writes may not have been
    checkpointed into the main file yet.
    """

    try:
        try:
            from . import waxa_common
        except ImportError:
            import waxa_common  # type: ignore

        path = str(waxa_common.assets_db_path() or "")
    except Exception:  # noqa: BLE001
        return ""
    if not path:
        return ""
    parts: list[str] = []
    for candidate in (path, path + "-wal"):
        try:
            stat = os.stat(candidate)
            parts.append(f"{stat.st_size}:{stat.st_mtime_ns}")
        except OSError:
            parts.append("-")
    return "|".join(parts)


def project_revision(conn: sqlite3.Connection, project_id: str) -> int:
    try:
        row = conn.execute(
            "SELECT revision FROM project_revisions WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0] or 0) if row else 0


def project_signature(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    revision: int | None = None,
    library: str | None = None,
) -> str:
    rev = project_revision(conn, project_id) if revision is None else int(revision)
    lib = library_marker() if library is None else library
    return f"r{rev}:{lib}"


def get_project_summary(
    conn: sqlite3.Connection,
    project_id: str,
) -> dict[str, Any] | None:
    """Project row + episode outline + counts, with no media/child hydration."""

    proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not proj:
        return None
    episodes = conn.execute(
        """
        SELECT id, code, kind, sort_order, title, synopsis, lifecycle,
               publish_title, publish_desc, publish_tags, updated_at
          FROM episodes
         WHERE project_id = ?
         ORDER BY sort_order ASC, created_at ASC
        """,
        (project_id,),
    ).fetchall()
    counts_row = conn.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM episodes WHERE project_id = ?) AS episodes,
          (SELECT COUNT(*) FROM shots WHERE project_id = ?) AS shots,
          (SELECT COUNT(*) FROM studio_assets WHERE project_id = ? AND lifecycle != 'archived') AS assets,
          (SELECT COUNT(*) FROM studio_documents WHERE project_id = ? AND lifecycle != 'archived') AS documents,
          (SELECT COUNT(*) FROM cuts WHERE project_id = ?) AS cuts,
          (SELECT COUNT(*) FROM episode_audio_cues WHERE project_id = ?) AS audio_cues,
          (SELECT COUNT(*) FROM episode_publications WHERE project_id = ?) AS publications
        """,
        (project_id,) * 7,
    ).fetchone()
    revision = project_revision(conn, project_id)
    signature = project_signature(conn, project_id, revision=revision)
    keys = proj.keys()
    return {
        "id": proj["id"],
        "title": proj["title"],
        "slug": proj["slug"],
        "category": proj["category"],
        "genre": proj["genre"],
        "style": proj["style"],
        "description": proj["description"],
        "tags": _json_list(proj["tags_json"]),
        "cover_asset_id": proj["cover_asset_id"],
        "aspect_ratio": (
            (proj["aspect_ratio"] if "aspect_ratio" in keys else "16:9") or "16:9"
        ),
        "created_at": proj["created_at"],
        "updated_at": proj["updated_at"],
        "episodes": [
            {
                "id": row["id"],
                "code": row["code"],
                "kind": row["kind"],
                "sort_order": row["sort_order"],
                "title": row["title"],
                "synopsis": row["synopsis"],
                "lifecycle": row["lifecycle"] or "active",
                "publish_title": row["publish_title"] or "",
                "publish_desc": row["publish_desc"] or "",
                "publish_tags": row["publish_tags"] or "",
                "updated_at": row["updated_at"],
            }
            for row in episodes
        ],
        "counts": {
            "episodes": int(counts_row["episodes"] or 0),
            "shots": int(counts_row["shots"] or 0),
            "assets": int(counts_row["assets"] or 0),
            "documents": int(counts_row["documents"] or 0),
            "cuts": int(counts_row["cuts"] or 0),
            "audio_cues": int(counts_row["audio_cues"] or 0),
            "publications": int(counts_row["publications"] or 0),
        },
        "revision": revision,
        "signature": signature,
    }
