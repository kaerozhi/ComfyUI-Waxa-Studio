"""Pure ``filename_prefix`` helpers shared by the save-to-project nodes.

Kept free of ComfyUI imports so the path rules can be unit-tested offline.

Token model mirrors the built-in Save Image node:

* Browser tokens such as ``%date:yyyy-MM-dd%`` and ``%KSampler.seed%`` are
  filled by the frontend before the prompt is queued.
* Server tokens such as ``%year%`` ``%month%`` ``%day%`` ``%width%`` ``%height%``
  are expanded later by ComfyUI's own ``folder_paths`` helper.

This module only normalizes separators and reserved characters; it must not
mangle whole ``%token%`` segments.
"""

from __future__ import annotations

import re

#: Windows-reserved characters that cannot appear in a file/directory name.
#: ``/`` and ``\\`` are path separators and are split out before this runs.
_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')

#: A whole widget token, e.g. ``%date:yyyy-MM-dd%`` or ``%KSampler.seed%``.
_TOKEN_SEGMENT = re.compile(r"^%[^%]+%$")

DEFAULT_PREFIX = "ComfyUI"

#: Segments that split a prefix into subfolders.
_SEPARATORS = re.compile(r"[\\/]+")


def _is_token_segment(segment: str) -> bool:
    return bool(_TOKEN_SEGMENT.match(segment))


def sanitize_save_prefix(prefix: str, *, default: str = DEFAULT_PREFIX) -> str:
    """Normalize a user-supplied ``filename_prefix`` into safe path segments.

    Literal segments have reserved characters replaced with ``_``. Whole
    ``%token%`` segments are left untouched: browser/server tokens are expanded
    later, and must not be mangled here.
    """
    raw = str(prefix or "").strip()
    if not raw:
        return default

    segments: list[str] = []
    for segment in _SEPARATORS.split(raw):
        segment = segment.strip()
        if not segment:
            continue
        if _is_token_segment(segment):
            segments.append(segment)
        else:
            segments.append(_ILLEGAL.sub("_", segment))

    if not segments:
        return default
    return "/".join(segments)


def unresolved_prefix_error(prefix: str) -> str | None:
    """Return a readable message if a segment still holds an illegal character.

    A whole ``%token%`` segment that reached the backend unresolved means the
    browser-side token expansion did not run (for example the prompt was queued
    through an API or script). Point that out instead of letting
    ``os.makedirs`` raise an opaque OS error.
    """
    for segment in _SEPARATORS.split(str(prefix or "")):
        if _ILLEGAL.search(segment):
            return (
                "filename_prefix contains an unresolved token or invalid character "
                f"({segment!r}); browser tokens such as %date:yyyy-MM-dd% are filled "
                "when the workflow runs in the ComfyUI browser."
            )
    return None
