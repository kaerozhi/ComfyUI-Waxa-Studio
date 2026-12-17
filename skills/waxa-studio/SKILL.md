---
name: waxa-studio
description: Operate Waxa Studio's post-generation media library, projects, character/scene/prop studio assets, storyboard timelines, script import, and directory reconciliation via HTTP+JSON alongside ComfyUI. Use when an agent needs to inspect, organize, generate into, or arrange shots/assets in Waxa Studio.
---

# Waxa Studio Agent Skill

Waxa Studio is the **post-generation curation, project organization, storyboard arrangement, and publishing workspace** paired with ComfyUI. External agents handle ideation, scripting, and driving ComfyUI/media generation; Waxa Studio stores the relational project graph (`waxa_studio.db`) on top of ComfyUI's asset library (`comfyui.db` + `waxa_asset_flags.db`).

## Base URL & Auth

- Standalone server (default): `http://127.0.0.1:8199`
- Embedded inside ComfyUI: `http://127.0.0.1:8188`
- Local loopback requests bypass LAN auth by default. For non-loopback/LAN calls, pass cookie/header from `/waxa/auth/status` & `/waxa/auth/login` (or `X-Waxa-Access-Code`).

## Core Agent Workflows

### 1. Browse & Search Generated Assets (`/waxa/assets/*`)
- `GET /waxa/assets/query?limit=100&offset=0&kind=all|image|video|audio&sort=file_time&order=desc&version_main=1&q=<query>`
  - Supports multi-token AND (`tag1 tag2`, `tag1,tag2`, `tag1+tag2`), OR (`tag1 OR tag2`), and exclusion (`-tag`).
- `GET /waxa/assets/meta?id=<asset_id>` — read prompt, workflow, resources, dimensions, rating, title, description, tags.
- `POST /waxa/assets/tag` / `POST /waxa/assets/rate` — update title/description/tags/rating.

### 2. Inspect Projects & Production Gaps (`/waxa/projects/*`)
- `GET /waxa/projects/list` — list all projects (`id`, `title`, `episode_count`, `studio_asset_count`).
- `GET /waxa/projects/get?id=<project_id>&episode_id=__auto__` — lazy-loaded project workspace (episodes, studio assets, documents, and shots for the selected episode).
- `GET /waxa/projects/production_plan?id=<project_id>&episode_id=<episode_id>` — structured production plan for the agent: lists all studio assets, episode shots, missing media slots, and audio cues so you know exactly what needs to be generated next.

### 3. Import Storyboard Scripts & Create Shots
- `POST /waxa/projects/import_script`
  - JSON: `{"project_id": "...", "episode_id": "...", "raw_text": "..."}`
  - Accepts Markdown tables, pipe-delimited rows, or structured headings (`Act / Scene / Clip / Title / Prompt / Seconds / ShotSize / Refs`).
- `POST /waxa/projects/shots` — create/update/reorder/archive/merge shots (`action`: `create`, `update`, `add_version`, `reorder`, `archive_batch`, `merge_versions`, `delete_batch`).

### 4. ComfyUI Node Integration
When building ComfyUI workflows for a Waxa project:
- **`WaxaLoadProjectAsset` / `WaxaLoadProjectAudio`**: binds project studio assets (characters, scenes, props, audio) into generation workflows so generated shots automatically record their `asset_refs`.
- **`WaxaSaveImageToProject` / `WaxaSaveVideoToProject`**: saves outputs directly into `Output/Projects/<Project>/<Episode>/ActXX_ScnXX_ClipXXX_<Title>_vN.ext` and attaches them to the episode storyboard.

### 5. Directory Sync, Reconcile & Normalize
If files were generated or moved manually under `Output/Projects/<Project>/<Episode>/`:
- `POST /waxa/projects/reconcile` — JSON: `{"project_id": "...", "episode_id": "...", "dry_run": false, "import_matched": true, "migrate_shots": true, "archive_unmatched": false}`
- `POST /waxa/projects/normalize` — JSON: `{"project_id": "...", "episode_id": "...", "dry_run": false}` — renames active shots to match the current timeline order (`ActXX_ScnXX_ClipXXX_<Title>_vN.ext`) and keeps `comfyui.db` / `waxa_studio.db` in sync.

### 6. Audio Cues & Publishing
- `POST /waxa/projects/audio_cues` — attach BGM / SFX / dialogue cues at `episode`, `act`, `scene`, or `shot` scope.
- `POST /waxa/projects/episodes` — update episode cover crops (`3:4`, `16:9`, `4:3`, `9:16`), synopsis, tags, and finalized cut (`record_cut`).

### 7. Tools Registry, Workflow Priority & LoRA Resolution (`/waxa/tools/*`)
Before generating images, videos, or audio for a project/episode, always query Waxa Studio's Tools registry instead of hardcoding workflows or LoRAs:
- `GET /waxa/tools/resolve?capability=<image_gen|image_edit|video_gen|video_edit|audio_gen>&project_id=<id>&episode_id=<id>&asset_ids=<sa_1,sa_2>`
  - Resolves the effective workflow/remote API following **`episode > project > global > priority`** inheritance.
  - Returns `selected_workflow` (with `file_path`, `file_format`, `base_model`, `slots`, or remote API `endpoint_url`/`api_model`), `priority_candidates` (ordered fallback list), `default_loras` (`accel`, `style`, `function`), and `character_recipes` strictly filtered to match `selected_workflow.base_model` (including `trigger_words` and weights).
- `GET /waxa/tools/list?capability=...` — list all scanned workflows and remote APIs in priority order.
- `GET /waxa/tools/loras?category=<action|art|characters|edit|nsfw|realistic|semi_realistic|turbo>&base_model=...` — inspect available categorized LoRAs.
- **Auto-extracted Character LoRA Recipes**: `GET /waxa/tools/resolve` automatically extracts character LoRA recipes (`<base_model>/characters/<lora>.safetensors` + weights) from ComfyUI generation metadata on character reference sheets when no manual recipe is pinned.

### 8. Continuous Long-Take Groups (`long_take_group_id`) & Video Splicing
When a shot sequence exceeds single-clip duration limits (e.g. MiniMax H3 12–15s at high resolution), users link adjacent shots on the storyboard timeline with a shared `long_take_group_id` (and optional `splice_overlap_frames`, default `1`):
- **API**: `POST /waxa/projects/shots` with `action: "link_long_take"` or `"unlink_long_take"`, `project_id`, `episode_id`, `left_shot_id`, `right_shot_id`.
- **Mandatory Serial Generation Rule**: Shots sharing the same non-empty `long_take_group_id` MUST be generated **strictly sequentially in `timeline_order`** (never in parallel):
  1. Generate shot 1 of the group normally.
  2. Before generating shot $k$ ($k \ge 2$), extract the **tail frame** (1 frame for static/slow camera shots) or **tail clip** (`splice_overlap_frames` frames for fast motion / camera movement) from shot $k-1$'s `active` video (`shot.media.path` / `url`).
  3. Feed that extracted frame/clip into shot $k$'s workflow as `first_frame` (image) or `ref_video_0` (motion tail reference), and write continuous action/lighting/camera prompts picking up from the exact end state of shot $k-1$.
  4. When exporting or assembling the final cut, trim overlapping reference frames (`trim_in_sec`) so the splice is seamless.
