"""SQLite schema and project-revision triggers for Waxa Studio."""

from __future__ import annotations

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    slug TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '系列短片',
    genre TEXT NOT NULL DEFAULT '剧情',
    style TEXT NOT NULL DEFAULT '电影写实',
    description TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    cover_asset_id TEXT NOT NULL DEFAULT '',
    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    code TEXT NOT NULL DEFAULT 'EP01',
    kind TEXT NOT NULL DEFAULT 'episode',
    sort_order INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    synopsis TEXT NOT NULL DEFAULT '',
    acts_json TEXT NOT NULL DEFAULT '{}',
    timeline_json TEXT NOT NULL DEFAULT '{}',
    publish_title TEXT NOT NULL DEFAULT '',
    publish_desc TEXT NOT NULL DEFAULT '',
    publish_tags TEXT NOT NULL DEFAULT '',
    covers_json TEXT NOT NULL DEFAULT '{}',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_ep_proj ON episodes(project_id, sort_order);

CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    timeline_order INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL DEFAULT '',
    act TEXT NOT NULL DEFAULT '第一幕',
    scene TEXT NOT NULL DEFAULT 'SCN 1',
    title TEXT NOT NULL,
    shot_size TEXT NOT NULL DEFAULT '中景',
    camera_move TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 5.0,
    trim_in_sec REAL NOT NULL DEFAULT 0.0,
    trim_out_sec REAL NOT NULL DEFAULT 0.0,
    prompt TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    dialogue_sfx TEXT NOT NULL DEFAULT '',
    finalized INTEGER NOT NULL DEFAULT 0,
    active_version_id TEXT NOT NULL DEFAULT '',
    asset_id TEXT NOT NULL DEFAULT '',
    long_take_group_id TEXT NOT NULL DEFAULT '',
    splice_overlap_frames INTEGER NOT NULL DEFAULT 1,
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_shots_ep ON shots(episode_id, timeline_order);
CREATE INDEX IF NOT EXISTS idx_studio_shots_proj ON shots(project_id);
CREATE INDEX IF NOT EXISTS idx_studio_shots_asset ON shots(asset_id);

CREATE TABLE IF NOT EXISTS shot_versions (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    version TEXT NOT NULL DEFAULT 'v1',
    asset_id TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    workflow_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_sv_shot ON shot_versions(shot_id);
CREATE INDEX IF NOT EXISTS idx_studio_sv_asset ON shot_versions(asset_id);

CREATE TABLE IF NOT EXISTS studio_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL DEFAULT 'character',
    name TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    appearance_prompt TEXT NOT NULL DEFAULT '',
    active_asset_id TEXT NOT NULL DEFAULT '',
    parent_id TEXT NOT NULL DEFAULT '',
    default_child_id TEXT NOT NULL DEFAULT '',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_assets_proj ON studio_assets(project_id);
CREATE INDEX IF NOT EXISTS idx_studio_assets_active ON studio_assets(active_asset_id);

CREATE TABLE IF NOT EXISTS studio_asset_versions (
    id TEXT PRIMARY KEY,
    studio_asset_id TEXT NOT NULL REFERENCES studio_assets(id) ON DELETE CASCADE,
    state_label TEXT NOT NULL DEFAULT '默认',
    version TEXT NOT NULL DEFAULT 'v1',
    asset_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_sav_asset ON studio_asset_versions(studio_asset_id);
CREATE INDEX IF NOT EXISTS idx_studio_sav_asset_id ON studio_asset_versions(asset_id);

CREATE TABLE IF NOT EXISTS shot_asset_refs (
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    studio_asset_id TEXT NOT NULL REFERENCES studio_assets(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (shot_id, studio_asset_id)
);

CREATE TABLE IF NOT EXISTS cuts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT REFERENCES episodes(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'editing',
    output_asset_id TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_cuts_proj ON cuts(project_id);
CREATE INDEX IF NOT EXISTS idx_studio_cuts_output ON cuts(output_asset_id);
CREATE INDEX IF NOT EXISTS idx_studio_projects_cover ON projects(cover_asset_id);
CREATE TABLE IF NOT EXISTS asset_paths (
    asset_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_paths_path ON asset_paths(path);
CREATE TABLE IF NOT EXISTS episode_publications (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    platform TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    views INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    favorites INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ep_pub_ep ON episode_publications(episode_id);
CREATE TABLE IF NOT EXISTS episode_audio_cues (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    scope_type TEXT NOT NULL DEFAULT 'episode',
    scope_key TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'bgm',
    studio_asset_id TEXT NOT NULL DEFAULT '',
    asset_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    volume REAL NOT NULL DEFAULT 1.0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ep_audio_ep ON episode_audio_cues(episode_id, scope_type);
CREATE TABLE IF NOT EXISTS studio_documents (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    episode_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'note',
    sort_order INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_studio_docs_proj ON studio_documents(project_id, sort_order);
CREATE TABLE IF NOT EXISTS document_slots (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES studio_documents(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'image',
    prompt TEXT NOT NULL DEFAULT '',
    ref_asset_ids_json TEXT NOT NULL DEFAULT '[]',
    asset_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_doc_slots_doc ON document_slots(document_id, sort_order);
CREATE TABLE IF NOT EXISTS studio_inspirations (
    id TEXT PRIMARY KEY,
    prompt TEXT NOT NULL DEFAULT '',
    intent TEXT NOT NULL DEFAULT 'note',
    intent_label TEXT NOT NULL DEFAULT '',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    project_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inspirations_updated ON studio_inspirations(updated_at DESC);
CREATE TABLE IF NOT EXISTS project_revisions (
    project_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tools_workflows (
    id TEXT PRIMARY KEY,
    capability TEXT NOT NULL DEFAULT 'image_gen',
    source_kind TEXT NOT NULL DEFAULT 'comfyui',
    name TEXT NOT NULL,
    file_path TEXT NOT NULL DEFAULT '',
    file_format TEXT NOT NULL DEFAULT 'api_json',
    base_model TEXT NOT NULL DEFAULT '',
    cover_path TEXT NOT NULL DEFAULT '',
    cover_asset_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    slots_json TEXT NOT NULL DEFAULT '{}',
    endpoint_url TEXT NOT NULL DEFAULT '',
    api_provider TEXT NOT NULL DEFAULT '',
    api_model TEXT NOT NULL DEFAULT '',
    api_key_enc TEXT NOT NULL DEFAULT '',
    default_params_json TEXT NOT NULL DEFAULT '{}',
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tools_wf_cap ON tools_workflows(capability, priority);
CREATE INDEX IF NOT EXISTS idx_tools_wf_path ON tools_workflows(file_path);
CREATE TABLE IF NOT EXISTS tools_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tools_loras (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    rel_path TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'other',
    sub_category TEXT NOT NULL DEFAULT '',
    base_model TEXT NOT NULL DEFAULT '',
    trigger_words TEXT NOT NULL DEFAULT '',
    cover_path TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tools_loras_cat ON tools_loras(category, sub_category, base_model);
CREATE TABLE IF NOT EXISTS tools_bindings (
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL DEFAULT '',
    capability TEXT NOT NULL,
    workflow_id TEXT NOT NULL DEFAULT '',
    accel_loras_json TEXT NOT NULL DEFAULT '[]',
    style_loras_json TEXT NOT NULL DEFAULT '[]',
    func_loras_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope_type, scope_id, capability)
);
CREATE TABLE IF NOT EXISTS studio_asset_lora_recipes (
    id TEXT PRIMARY KEY,
    studio_asset_id TEXT NOT NULL REFERENCES studio_assets(id) ON DELETE CASCADE,
    base_model TEXT NOT NULL,
    loras_json TEXT NOT NULL DEFAULT '[]',
    trigger_words TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE (studio_asset_id, base_model)
);
CREATE INDEX IF NOT EXISTS idx_asset_lora_recipes_sa ON studio_asset_lora_recipes(studio_asset_id);
"""


def revision_triggers_sql() -> list[str]:
    """Triggers that bump ``project_revisions`` on every project-affecting write.

    A timestamp with one-second resolution cannot tell two saves in the same
    second apart.  A small revision counter gives project polling an exact
    change marker without scanning every child table on each request.
    """

    bump = (
        "UPDATE project_revisions SET revision = revision + 1, "
        "updated_at = datetime('now') WHERE {};"
    )
    direct = (
        "episodes",
        "shots",
        "studio_assets",
        "cuts",
        "episode_publications",
        "episode_audio_cues",
        "studio_documents",
        "document_slots",
    )
    out: list[str] = []

    def wrap(name: str, event: str, body: str) -> None:
        out.append(
            f"CREATE TRIGGER IF NOT EXISTS {name} {event} BEGIN {body} END"
        )

    wrap(
        "waxa_projects_rev_ai",
        "AFTER INSERT ON projects",
        "INSERT OR IGNORE INTO project_revisions (project_id, revision, updated_at) "
        "VALUES (NEW.id, 0, NEW.updated_at); " + bump.format("project_id = NEW.id"),
    )
    wrap(
        "waxa_projects_rev_au",
        "AFTER UPDATE ON projects",
        bump.format("project_id = NEW.id"),
    )
    wrap(
        "waxa_projects_rev_ad",
        "AFTER DELETE ON projects",
        "DELETE FROM project_revisions WHERE project_id = OLD.id;",
    )
    for table in direct:
        short = table.replace("studio_", "")
        wrap(
            f"waxa_{short}_rev_ai",
            f"AFTER INSERT ON {table}",
            bump.format("project_id = NEW.project_id"),
        )
        wrap(
            f"waxa_{short}_rev_au",
            f"AFTER UPDATE ON {table}",
            bump.format("project_id IN (OLD.project_id, NEW.project_id)"),
        )
        wrap(
            f"waxa_{short}_rev_ad",
            f"AFTER DELETE ON {table}",
            bump.format("project_id = OLD.project_id"),
        )
    child = (
        ("shot_versions", "shot_id", "shots"),
        ("studio_asset_versions", "studio_asset_id", "studio_assets"),
        ("shot_asset_refs", "shot_id", "shots"),
    )
    for table, key, parent in child:
        short = table.replace("studio_", "")
        for suffix, event, which in (
            ("ai", "INSERT", "NEW"),
            ("ad", "DELETE", "OLD"),
        ):
            expr = f"(SELECT project_id FROM {parent} WHERE id = {which}.{key})"
            wrap(
                f"waxa_{short}_rev_{suffix}",
                f"AFTER {event} ON {table}",
                bump.format(f"project_id = {expr}"),
            )
        wrap(
            f"waxa_{short}_rev_au",
            f"AFTER UPDATE ON {table}",
            " ".join(
                bump.format(
                    f"project_id = (SELECT project_id FROM {parent} WHERE id = {which}.{key})"
                )
                for which in ("OLD", "NEW")
            ),
        )
    return out
