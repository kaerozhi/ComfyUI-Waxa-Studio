"""Single version source for the Python package and served pages."""

from __future__ import annotations

VERSION = "0.8.10"


def cache_query() -> str:
    return f"?v={VERSION}"


def asset_url(filename: str) -> str:
    return f"/waxa/static/{filename.lstrip('/')}?v={VERSION}"


def page_meta() -> str:
    return f'<meta name="waxa-version" content="{VERSION}">'


def render_page(template: str) -> str:
    """Fill version tokens used by the standalone HTML templates."""

    return (
        template.replace("__WAXA_VERSION__", VERSION)
        .replace("__WAXA_VERSION_META__", page_meta())
    )
