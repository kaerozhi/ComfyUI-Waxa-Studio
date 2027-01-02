---
name: waxa-studio
description: Operate Waxa Studio's asset library, projects, character/scene/prop studio assets, episode/storyboard timeline, script import, document slots, tools (workflow/LoRA) resolution, and directory reconciliation over HTTP+JSON or stdio MCP. Use when an agent needs to search generated assets, inspect project production gaps, import a script, write generated media back to a shot, or resolve the available workflows and LoRAs.
---

# Waxa Studio Agent Skill

Waxa Studio is the **post-generation curation, project organization, storyboard arrangement, and publishing workspace** paired with ComfyUI. External agents handle ideation, scripting, and driving ComfyUI / external media generation; on top of ComfyUI's asset library (`comfyui.db` + `waxa_asset_flags.db`), Waxa Studio stores a relational project graph in a SQLite project database (`waxa_studio.db`): project → episode → act/scene/shot → asset versions, document slots, audio cues, and cuts.

The backend ships **no** built-in AI chat or generation interface and keeps no separate model config. Agents connect through one of two paths:

1. **HTTP+JSON API** of a running service (embedded in ComfyUI or the standalone server).
2. **Optional stdio MCP server** `mcp_server.py`, which reads/writes the project DB directly for MCP-compatible agents.

## 1. Base URL & Auth

### 1.1 Base URLs

- Embedded in ComfyUI: `http://127.0.0.1:8188`
- Standalone server: `http://127.0.0.1:8199` (port overridable via env `WAXA_PORT`; launch `python standalone.py --port 8199 --output-dir <Output>`)

Every endpoint is prefixed with `/waxa`. Media is served through `/waxa/media/file?id=<asset_id>` and `/waxa/media/thumb?id=<asset_id>&w=320`.

### 1.2 Auth rules

- **Loopback** (`127.0.0.1` / `localhost`) requests bypass LAN auth by default and can call the API directly.
- **Non-loopback / LAN** calls must log in with the access code first:
  1. `GET /waxa/auth/status` → `{ "authenticated": bool, "local": bool, "session": {...}? }`; `authenticated=false` when not authenticated.
  2. `POST /waxa/auth/login` with JSON `{ "code": "<access code>", "label": "<optional device name>" }`; on success returns `{ "ok": true, "session": {...}, "next": "..." }` and sets the HttpOnly cookie `waxa_session`.
  3. Send that cookie on later requests; browser-originated writes also require the `X-Waxa-CSRF` header for origin verification.
- There is no separate "access-code header": the API credential is the logged-in session cookie. No login is needed for loopback debugging.
- The MCP stdio path opens the local DB file directly and does not go through HTTP auth.

### 1.3 Conventions

- Reads are mostly `GET` with query params; writes are mostly `POST` with a JSON body (a few deletes are `DELETE`).
- Errors return `{ "error": "<code>", "message": "..." }`; missing resources are 404, invalid input is 400.
- Local resource ids (project/episode/shot/asset/slot/cue, …) use the `prefix_hex8` shape; ComfyUI asset ids are UUIDs and must not be mixed.
- Write endpoints dispatch on the `action` field; `dry_run=true` previews without persisting.

## 2. Asset Search & Metadata (`/waxa/assets/*`)

### 2.1 Search assets

`GET /waxa/assets/query`

| Param | Description |
| --- | --- |
| `media_type` | `all` (default) / `image` / `video` / `audio` |
| `q` | Full-text search (name / title / description / tags) |
| `tags` | Comma-separated tags, AND-ed with the query |
| `rating` | `all` (default) / `none` / `1`–`5` |
| `version` | `all` (default) / `any` / `main` (primary version) / a specific version-set name |
| `sort` | `generated` (default) / `created` / `name` / `size` / `rating` |
| `order` | `desc` (default) / `asc` |
| `limit` | 1–200, default 60 |
| `offset` | Pagination offset, default 0 |
| `after` / `before` | Filter by generation date range |
| `folder` / `folder_recursive` | Folder filter; `folder_recursive=1` recurses into subfolders |
| `has_meta` | `1` returns only assets with metadata |
| `search_field` | `tag` / `name`; default searches name/title/description/tags |

`q` query syntax:

- **OR**: separate groups with ` OR `, e.g. `cat OR dog`.
- **AND**: multiple tokens in one group split by space, comma, or `+`, e.g. `red hood`.
- **Exclusion**: prefix a token with `-` or `!`, e.g. `-nsfw`.
- **Within-token alternatives**: split with `|`, e.g. `cat|kitten`.

### 2.2 Metadata & auxiliary queries

- `GET /waxa/assets/meta?id=<asset_id>&light=1` — prompt, workflow, referenced resources, dimensions, rating, title, description, tags, etc.; `light=1` returns lightweight fields only.
  - The returned `prompt` / `negative_prompt` are the user-side words: system/role instructions spliced by enhancers and orphaned system panels left unwired on the canvas are not treated as the main prompt; closed `think` reasoning traces are stripped. In pure anti-prompt / enhancer workflows where the static graph saved no user words, the prompt may be empty.
- `GET /waxa/assets/tags` — all tags with counts.
- `GET /waxa/assets/durations?ids=<a,b>` — video/audio durations.
- `GET /waxa/assets/versions?id=<asset_id>` — version set of one asset.
- `GET /waxa/assets/stats` / `GET /waxa/assets/folders` / `GET /waxa/assets/batches?min=2` / `GET /waxa/assets/duplicates`.
- Writes (available in embedded mode; the standalone read-only side returns `not_supported`): `POST /waxa/assets/delete`, `/waxa/assets/move`, `/waxa/assets/batch`, `/waxa/assets/duplicates/merge`, `POST /waxa/assets/index`, `GET /waxa/assets/index/status`, `POST /waxa/assets/scan`.

> Note: tag/rating/title/description writes go through the asset batch or project-asset endpoints. There is **no** standalone `/waxa/assets/tag` or `/waxa/assets/rate` endpoint.

## 3. Projects, Episodes & Production Gaps (`/waxa/projects/*`)

### 3.1 List & choices

- `GET /waxa/projects/list?include_archived=0` → `{ "projects": [ { "id", "title", "name", "episode_count", "shot_count", "asset_count", ... } ] }` (compatibility aliases `episodes`/`clips`/`resources` are also provided).
- `GET /waxa/projects/choices` — project choices for node dropdowns.
- `GET /waxa/projects/episode_choices?project=<pid>` — episode choices; add `structured=1` for `items`.
- `GET /waxa/projects/asset_choices?project=<pid>&episode_id=<eid>&structured=1&media_kind=image|video|audio` — project asset choices (characters/scenes/props/style refs). An empty `episode_id` returns project-wide assets only; a specific episode returns project-wide assets plus that episode's private assets.
- `GET /waxa/projects/audio_choices?project=<pid>&episode_id=<eid>` — audio asset choices with the same episode scoping rules.

### 3.2 Read project & production plan

- `GET /waxa/projects/get?id=<pid>&episode_id=<eid>&view=summary|brief|light&include_archived=0`
  - Full project view (episodes, project assets, documents, shots of the selected episode); omit `episode_id` for lazy loading; `view=summary/brief/light` returns a compact summary.
- `GET /waxa/projects/summary?id=<pid>` — project summary.
- `GET /waxa/projects/plan?project_id=<pid>|id=<pid>&episode_id=<eid>` — episode production plan: missing document illustration/media slots, empty shots, local paths of referenced assets, audio cues.
  - `&scope=workspace` returns the whole-project workspace plan (gaps and asset paths across all episodes).

> The old `/waxa/projects/production_plan` endpoint has been renamed to `/waxa/projects/plan`.

### 3.3 Create / update / delete project

- `POST /waxa/projects/create` — JSON `{ "title" | "name", ... }`.
- `POST /waxa/projects/update` — `{ "id", ... }`.
- `DELETE /waxa/projects/delete?id=<pid>`.

### 3.4 Project & Episode Studio Assets (`/waxa/projects/assets`, `/upload_studio_asset`)

- `POST /waxa/projects/assets`, JSON body with `project_id`, dispatched by `action`:
  - `create` / `update` — create or update a studio asset (`type`, `name`, `summary`, `appearance_prompt`, `active_asset_id`, `parent_id`, `episode_id`, `lifecycle`). An empty `episode_id` makes it project-wide; setting `episode_id` scopes it to that episode only.
  - `add_version` / `remove_version` — append or remove a version on a studio asset.
  - `group` / `set_default` / `merge` — merge into multi-version or group into a parent/child collection and set the default child.
  - `move` / `copy` — move or copy an asset across projects or between project-wide and episode scope (`studio_asset_id`, `target_project_id`, `target_episode_id`).
  - `bulk_type` / `bulk_delete` / `delete` / `delete_file` — batch retype or delete records / underlying media.
- `POST /waxa/projects/upload_studio_asset` — multipart upload of a local image/video/audio file directly as a studio asset (`project`, optional `episode_id`, `type`, `name`, `file`).

## 4. Script Import & Storyboard Editing (`/waxa/projects/shots`, `/import_script`)

### 4.1 Import a script

`POST /waxa/projects/import_script`

```json
{ "project_id": "...", "episode_id": "...", "text": "..." }
```

- Text field is `text` (legacy alias `script`).
- Accepts Markdown tables, pipe-delimited rows, or structured headings; column headers may include `Act / Scene / Clip / Title / Prompt / Seconds / ShotSize / Refs`. Batch-creates empty placeholder shots from the parsed result.

### 4.2 Shot writes

`POST /waxa/projects/shots`, common body fields `project_id`, `episode_id`; `action` values:

| action | Purpose |
| --- | --- |
| `create` | Create a shot |
| `update` | Update shot metadata (title, prompt, duration, shot size, reference assets, `finalized`, `agent_feedback`, …) |
| `add_version` | Append a generated version to the shot |
| `reorder` | Reorder on the timeline |
| `move` / `copy` | Move or copy shots across positions or across projects/episodes |
| `delete` / `delete_batch` | Delete one / batch-delete shots |
| `archive_batch` | Batch archive |
| `finalize_batch` | Batch lock/unlock finalized status (`finalized`: `true` / `false`) |
| `merge_versions` | Merge versions |
| `split` | Split a shot |
| `dissolve_group` / `archive_group` / `delete_group` | Dissolve / archive / delete an act or scene group |
| `replace_asset` | Replace the asset referenced by the shot |
| `link_long_take` / `unlink_long_take` | Bind / unbind a long-take group (default `splice_overlap_frames=22`) |
| `extract_long_take_tail` | Extract the last `splice_overlap_frames` (default 22) frames with synced audio from the preceding shot as a reference video (`path` / `asset_id`) |

> **Finalized lock & revision feedback**: when inspecting shots or `plan`, NEVER overwrite or regenerate a shot with `finalized=true`; when `agent_feedback` is non-empty, prioritize revising the prompt and appending a new version per the user's feedback.

## 5. Documents & Placeholder Slots (`/waxa/projects/documents`)

`POST /waxa/projects/documents`, `action` values:

- `create` — new inspiration note / chapter / script / outline (`kind`: `note` / `chapter` / `script` / `outline`).
- `update` / `delete`.
- `create_slot` — insert an image / video / audio placeholder slot inside a document (`kind`: `image` / `video` / `audio`; optional `prompt`, `ref_asset_ids`).
- `update_slot` / `delete_slot`.
- `promote` — promote a document/slot to a project asset.

To write an externally generated file back into a slot: register the local file in the asset library first, then bind its `asset_id` to the slot (HTTP side: asset registration + slot update; MCP side: `fill_document_slot`, see §12).

## 6. Tools Registry & Workflow / LoRA Resolution (`/waxa/tools/*`)

Before generating images, videos, or audio for a project/episode, **query the tools registry** instead of hardcoding workflows or LoRAs.

### 6.1 Resolve effective tool

`GET /waxa/tools/resolve?capability=<cap>&project_id=<pid>&episode_id=<eid>&asset_ids=<sa1,sa2>`

- `capability`: `image_gen` / `image_edit` / `video_gen` / `video_edit` / `audio_gen` (common aliases like `txt2img`, `img2img`, `i2v`, `t2v` are normalized).
- Inheritance: **episode > project > global > highest-priority enabled workflow**.
- Response shape:

```json
{
  "ok": true,
  "capability": "image_gen",
  "selected_workflow": { "id", "file_path", "file_format", "base_model", "slots", "cover_path", ... },
  "workflow_source": "episode|project|global|priority_default",
  "priority_candidates": [ /* ordered workflow / remote-API candidates */ ],
  "default_loras": {
    "accel": [], "accel_source": "...",
    "style": [], "style_source": "...",
    "function": [], "function_source": "..."
  },
  "character_recipes": [ /* filtered by selected_workflow.base_model */ ]
}
```

- `character_recipes` keeps only character LoRAs matching the selected workflow's `base_model` (with `trigger_words` and weights); when no recipe is pinned manually, it is auto-extracted from the ComfyUI generation metadata on the character reference sheet.
- Remote-API candidates carry `endpoint_url` / `api_model` and similar fields.

### 6.2 Other tool endpoints

- `GET /waxa/tools/list?capability=<cap>` — all scanned workflows and remote APIs in priority order.
- `GET /waxa/tools/loras?category=<...>&base_model=<...>` — categorized LoRAs; `category` is one of the 8 flat categories: `action` / `art` / `characters` / `edit` / `nsfw` / `realistic` / `semi_realistic` / `turbo`.
- `GET /waxa/tools/cover` / `/waxa/tools/lora_cover` — cover images.
- `GET/POST /waxa/tools/bindings` — per-scope (global/project/episode) workflow and LoRA bindings per capability.
- `GET/POST /waxa/projects/asset_recipes?studio_asset_id=<sa>` — character LoRA recipes; `POST` `action`: `save` / `delete` / `extract` (extract and save from reference-sheet metadata).
- Writes: `POST /waxa/tools/settings`, `/waxa/tools/scan`, `/waxa/tools/save`, `/waxa/tools/reorder`, `/waxa/tools/delete`, `/waxa/tools/loras/scan`, `/waxa/tools/bindings`.

## 7. ComfyUI Node Integration

Use these nodes in ComfyUI workflows for a Waxa project (category `Waxa Tools`):

**Load nodes**

- `WaxaLoadProjectAsset` — bind a project character / scene / prop / style reference; outputs reference images and `project_name`.
- `WaxaLoadProjectAudio` — bind voice reference / dialogue / BGM / SFX.
- `WaxaLoadProjectVideo` — bind a reference video (outputs reference frames, reference audio track, and video).
- All three pickers provide an ownership selector for project-wide or one episode's assets. When an episode is selected, the list contains both project-wide assets and that episode's private assets. Execution resolves media from each selected `studio_asset_id` and does not depend on the active filter.

**Save nodes**

- `WaxaSaveImageToProject`
- `WaxaSaveVideoToProject`
- `WaxaSaveAudioToProject`

Save nodes write outputs to the ComfyUI output directory and register them in the asset library, optionally attaching them to the project timeline directly. The in-project save path looks like:

```
Output/Projects/<Project>/<Episode>/ActXX_ScnXX_ClipXXX_<Title>_vN.ext
```

Save-node targets support `__auto__` (reuse the current project/episode); `filename_prefix` expands ComfyUI `%date:...%` and `%Node.widget%` tokens and validates reserved path characters; title, description, and extra tags can be written to asset metadata via node parameters.

## 8. Audio Cues & Episode Metadata

### 8.1 Audio cues

`POST /waxa/projects/audio_cues`, `action`:

- `create` — `{ project_id, episode_id, scope_type: episode|act|scene|shot, scope_key, role: bgm|sfx|dialogue, title, asset_id }`.
- `delete` — `{ project_id, cue_id }`.

### 8.2 Episodes & cuts

- `POST /waxa/projects/episodes` — `action`: `create` / `update` / `update_publish` / `save_publication` / `delete_publication` / `delete`; updates cover crop ratio, synopsis, tags, and finalized cut.
- `POST /waxa/projects/cuts` — cut management: `create` / `scan` / `scan_preview` / `confirm_scan` / `delete` / `set_active_version` (`scan` finds any audio/video in the episode folder and confirms them by BGM / dialogue / SFX).
- `POST /waxa/projects/clips` — append clips to an episode.

## 9. Directory Sync, Reconciliation & Filename Normalization

If files were generated or moved manually under `Output/Projects/<Project>/<Episode>/`:

- `POST /waxa/projects/sync_dir` — scan the episode folder and sync matched clips onto the episode timeline.
- `POST /waxa/projects/reconcile` — three-way reconciliation (directory / asset library / project DB).
  - Body: `{ project_id | id, episode_id, action: "reconcile" | "normalize", dry_run, import_matched, migrate_shots, copy_shared, archive_unmatched }`.
  - `action="reconcile"` (default): import matched, migrate shots, archive unmatched.
  - `action="normalize"`: rename active shots to match the current timeline order; params `dry_run`, `rename_archived`.

> Filename normalization is a `normalize` action of `reconcile`, not a standalone endpoint. The old `/waxa/projects/normalize` route no longer exists.

## 10. Long-Take Groups & Serial Generation (22-Frame Tail Video Standard)

When a shot sequence exceeds single-clip duration limits (e.g. 12–15 s at high resolution), adjacent shots are bound into a long-take group via a shared `long_take_group_id` (default `splice_overlap_frames=22`, matching MiniMax H3's native ~0.92s audio-video overlap pin at 24fps; configurable `0–120` per shot):

- `POST /waxa/projects/shots` with `action` `link_long_take` / `unlink_long_take`, plus `project_id`, `episode_id`, `left_shot_id`, `right_shot_id` (optional `overlap_frames`).
- `POST /waxa/projects/shots` with `action` `extract_long_take_tail`, plus `project_id`, `episode_id`, `shot_id` (optional `overlap_frames`): uses FFmpeg to extract the trailing **22 frames (video + synced audio)** from the preceding shot's `active` video into `_long_take_refs/`, registers it in the asset DB, and returns `{ path, asset_id, url, overlap_frames, fps, duration_sec }`.
- **Mandatory serial & 22-frame video reference rule**: shots sharing the same non-empty `long_take_group_id` MUST be generated strictly sequentially in `timeline_order` (never in parallel), and **MUST NOT rely on a single static last frame for I2V** (a single frame loses camera velocity, motion inertia, lighting/style consistency, and audio cadence):
  1. Generate shot 1 of the group normally.
  2. Before generating shot $k$ ($k \ge 2$), call `extract_long_take_tail` to extract the trailing `splice_overlap_frames` (default **22 frames**) **video + audio reference clip** from shot $k-1$.
  3. Feed that tail clip into shot $k$ as `ref_video_0` (or MiniMax H3's 22-frame native continuation input); motion speed, camera trajectory, lighting, and audio prompts must continue smoothly from shot $k-1$'s end state.
  4. **Automatic head-overlap trim**: Waxa Studio automatically trims the leading `splice_overlap_frames` from shots $k \ge 2$ during **timeline continuous playback, MP4 final cut stitching, and FCP7 NLE XML export** — no manual double-trimming required.

## 11. Inspiration Library & Creation Intent

- `GET /waxa/inspirations?limit=50` — inspiration list.
- `POST /waxa/inspirations` — `{ prompt, attachments: [...], project_id?, intent? }`.
- `POST /waxa/inspirations/delete` — `{ id }`.
- `POST /waxa/inspirations/promote` — `{ id, project_id?, new_project_title? }`; promote an inspiration to a new project or merge into an existing one.
- `POST /waxa/create/interpret` — `{ prompt, attachments: [...], save: false, project_id?, intent? }`; parse creation intent; with `save=true` it also persists an inspiration record.

## 12. Optional stdio MCP Server

Without HTTP, call the same project data over stdio with JSON-RPC 2.0 (protocol `2024-11-05`):

```bash
python mcp_server.py --db <waxa_studio.db> [--output-dir <Output>]
```

`--db` sets `WAXA_STUDIO_DB`; `--output-dir` sets `WAXA_OUTPUT_DIR`. Available tools:

| Tool | Purpose |
| --- | --- |
| `list_projects` | List all projects with episode/shot/asset counts |
| `get_project_workspace_plan` | Project-level gap overview: missing document slots, empty shots, referenced asset local paths |
| `get_episode_plan` | Episode production plan: missing shots, coordinates, prompts, reference asset paths, audio cues |
| `upsert_document` | Create/update a note, chapter, script, or outline |
| `create_document_slot` | Create an image/video/audio placeholder slot in a document |
| `fill_document_slot` | Register a local generated file and bind it to a document slot |
| `import_storyboard_script` | Batch-create placeholder shots from Markdown / CSV / JSON script text |
| `fill_shot_from_file` | Register a local file and attach it as a new version to a shot coordinate (act/scene/clip; `clip_mode`: `update` / `insert`) |
| `attach_audio_cue` | Attach a local audio file to episode/act/scene/shot (BGM / SFX / dialogue) |
| `list_providers` | List configured generation backends (ComfyUI, local import, external APIs) |

## 13. Other Backend Capabilities (Reference Index)

- Video: `POST /waxa/video/probe`, `/waxa/video/stitch`, `/waxa/video/project`; `GET /waxa/video/progress`.
- NLE Export: `POST /waxa/projects/export` (`format`: `fcp7_xml` / `jianying` / `edl`, `fps`: `24|25|30|60`, optional `act` / `scene`; includes embedded video audio tracks and audio cues).
- Montage: `POST /waxa/montage`.
- Asset organization: `GET/POST /waxa/organize/config`; `POST /waxa/organize/preview`, `/waxa/organize/run`, `/waxa/organize/file`.
- Publishing: `GET/POST /waxa/publish/settings`, `GET/POST /waxa/settings/general`, `POST /waxa/publish/piclist/heartbeat`, `/waxa/publish/piclist/upload`, `GET /waxa/providers`.

## 14. Recommended Agent Workflow

1. `GET /waxa/projects/list` to find the target project; `GET /waxa/projects/plan?scope=workspace` for global gaps, or the episode `plan` for episode gaps; skip `finalized=true` shots and prioritize shots with `agent_feedback`.
2. Per capability, `GET /waxa/tools/resolve` for the selected workflow, default LoRAs, and matched character recipes; use `asset_choices` / `audio_choices` or asset search when reference images/audio/video are needed.
3. Before generating, record characters/scenes/props as `asset_refs` via load nodes (or HTTP binding); order long-take groups serially first.
4. Generated media is registered by save nodes, or written back to the shot/slot via MCP `fill_shot_from_file` / `fill_document_slot`.
5. Manually saved files are reconciled with `sync_dir` / `reconcile`; use `normalize` to tidy filenames when needed.
