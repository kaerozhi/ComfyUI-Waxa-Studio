# ComfyUI Waxa Studio

English | [中文](README.md)

The part of ComfyUI that happens *after* the image exists and *into* editing: an asset manager that browses the whole library, rates/tags/versions outputs, and publishes straight to Civitai or a local [PicList](https://github.com/Kuingsmile/piclist) host — plus a standalone **Project View** storyboard timeline referencing the ComfyUI asset library directly, and companion save nodes.

![Asset manager](https://media.kaerozhi.com/2026/12/0e1c39aaf6dd266edd0ab2e42a3b7c66.png)

## Why it exists

ComfyUI's built-in asset panel only covers the current session. Sorting is limited, there is no rating, no tag filter, no "sort by generation date", and the link between an image and its prompt only half shows up in the lightbox. Three things got annoying every day:

- **Can't find it.** Tens of thousands of images, and you want that one picture from last week made with a particular checkpoint — the only tool is scrolling.
- **Can't organise it.** The output folder flattens out, and every file is named `ComfyUI_00001_`.
- **Can't ship it.** Posting to Civitai means opening a browser, copying the prompt, retyping title and tags; putting an image in a blog post means dragging it to an image host again.

So this pack doesn't pile up nodes. It adds tools in three directions: **retrieve** (a standalone asset browser plus a sidecar index), **organise** (templated filing), **publish** (Civitai, PicList, model-name normalisation). All of it shares one prerequisite: ComfyUI's asset system must be on.

Everything ends up in one right-click menu — the screenshot below is basically the whole promise of the pack: see the original, grab the prompt, send the workflow back to ComfyUI, publish it, or just delete it.

![Right-click menu](https://media.kaerozhi.com/2026/12/3ad694b9457bd7e7def1531d955b3e4e.png)

## Features

### 1. Asset browser

A standalone page at `http://127.0.0.1:8188/waxa/assets`, served by ComfyUI's own aiohttp without loading the front-end SPA — refreshing only reloads this one page, in a few hundred milliseconds, so it can sit on a second monitor as a gallery window.

![Toolbar and filters](https://media.kaerozhi.com/2026/12/18a46221b8784034cf17ef19f8d39d64.png)

- **Masonry grid** at native aspect ratio, row-first — the top row is the newest set;
- **Retrieval**: search (filename / tags), sort (generated / indexed / name / size / rating), rating, scope (media / output / input / temp), type (image / video / audio), filters (has metadata / has workflow / has prompt / date range / tags);
- **Folder tree**: lazily loaded under the output, input and temp roots, with a toggle for including subfolders;
- **Remembered state**: filters and page number are stored locally, so reopening lands where you left off;
- **Narrow screens**: below 1180px the toolbar collapses to one row, sort and filters merge into a panel, while refresh, organise and folder stay separate.

![Narrow toolbar](docs/shots/06-narrow-toolbar.png)

Workflows and prompts don't live in ComfyUI's asset DB. The first time you filter by either, a read-only sidecar index is built in the background (PNG text chunks only, pixels are never decoded), then updated incrementally by file mtime.

### 2. Lightbox, details, and multi-version sets

![Lightbox and details](https://media.kaerozhi.com/2026/12/0de5cdbc7553c6f56809f83c0286cdbf.png)

Clicking a card opens it in place; `←` / `→` page through. The side panel has two sections: **asset info** (title, description, tags, linked projects, version switcher) on top, **generation data** (checkpoint, LoRAs and weights, prompt, generation duration, steps / CFG / seed / sampler / size) below, with clickable tags and project links.

![Edit asset info](https://media.kaerozhi.com/2026/12/b8c4ed95fc80924b19d8f502819cf6e5.png)

![Multi-version assets](https://media.kaerozhi.com/2026/12/ea5a0e43c44639cc0de14e2b290aaf67.png)

The lightbox is fully keyboard driven:

| Key | Action |
|---|---|
| `0`–`5` | Rate, `0` clears |
| `D` / `Del` / `Backspace` | Delete the asset and the file on disk (with confirmation) |
| `A` | Archive: remove from the manager only, keep the file |
| `P` | Publish to Civitai (no-op if disabled in settings) |
| `U` | Upload to PicList (no-op if disabled in settings) |
| `E` | Edit title / description / tags |
| `←` `→` / `Esc` | Page / close |

Videos (MP4 / WebM) use the same panel: ComfyUI's SaveVideo writes prompt and workflow into container tags, and the lightbox reads them back the same way.

### 3. Selection and batch actions

![Marquee selection and batch bar](https://media.kaerozhi.com/2026/12/dc867546045373eb3768761bdc0b5017.png)

- **Checkboxes**: top-left of each card on hover; `Shift`-click selects a range;
- **Marquee**: drag on the grid, with Explorer-like rules — plain drag reselects, `Shift` adds, `Ctrl` inverts, `Alt` restarts; dragging from a card also works, and only counts past 5px;
- **Batch**: select all / clear selection (a full page, side by side, as inverses of each other), rate (including clearing), append tags, archive, or delete with the files. Items are counted individually — one failure doesn't abort the rest.

**Stitch into one image** (batch bar → Edit… → Stitch into one image)

With 2–9 images selected, the batch bar grows an "Edit…" menu; image stitching is first, video stitching after.

This isn't a nine-grid. Rows are laid out by proportion: every row fills the full canvas width, and its height comes from the aspect ratios of the images in that row — so there are no empty cells and no letterboxing. The widest picture naturally takes a row of its own, the rest pair up below: two → side by side, three → one large and two small, four → a quad, nine → 3×3. You can also pin the row or column count directly.

![Result: two portraits on top, the widest image filling the bottom row](docs/shots/13-image-stitching-example.jpg)

- By default every image is shown whole, never cropped; differing ratios only change row height;
- To flush the row edges, switch "cell fill" to "crop each row evenly" and the overflow is trimmed from the centre;
- Leave "output long edge" empty to keep source sizes, or give a number and the whole canvas scales proportionally to that edge. It doesn't ask for total megapixels because the canvas shape depends on the layout — "6 megapixels" tells you nothing about the actual result;
- "Border" is added after scaling, in exact pixels, and is not affected by the scale. Default 0;
- Gap defaults to 0, background to white; you can pick another colour or go transparent (PNG);
- Each cell can carry the asset title (whichever of title / description / tags you filled in), and the canvas can take a top headline;
- Order is list order; what you see is what you get.

![Stitch settings](docs/shots/12-image-stitching.png)

The result goes to `output/waxa_montage/montage_<timestamp>.png`, is registered in the asset library automatically, and skips auto-organise (so a template won't move it another level down). Without a specified long edge the canvas is 1200–2000px wide, following the sources rather than upscaling; there is also a total pixel budget so a 16K monster can't eat your RAM.

The limit is 9 images. More than that is unreadable as thumbnails on any platform, and 3×3 is the shape people already expect.

**Stitch into one video** (batch bar → Edit… → Stitch into one video)

Opens with 2–20 videos selected. Preview on top, a **horizontal** timeline below — laid out left to right like every editor, so the order is obvious at a glance. Clip width follows the trimmed duration, so the strip reads at the proportions of the final cut; on a phone you scroll it sideways and playback pulls the active clip into view.

- **Scrub**: press and drag sideways on a clip to move the playhead, and it stays on that frame when you let go — crossing a boundary continues into the next clip; ▶ plays from there to the end;
- **Reorder**: drag the header strip (index, duration) left or right, with a vertical insertion line as feedback;
- **Trim**: drag the handles at either end to set in / out points; the preview shows the exact frame while you drag, the clip temporarily expands to its full source length, and the discarded part is dimmed so you can see what you're giving up;
- **Add / remove**: the × at the right of a header removes that clip (at least one stays; with only one left, "stitch and save" and "export project" are disabled); the "＋ add video" block at the end of the strip opens a searchable picker and appends to the end;
- **Playback**: ▶ plays from the playhead to the end and returns to the start; ⏮ jumps back to the start. A clock shows "position / total length" and the playhead tracks along the timeline;
- Output settings live behind "Output settings" at the bottom right and overlay the timeline instead of opening another layer: resolution (follow the first clip / 480p / 720p / 1080p), what to do when frames disagree (letterbox / crop to fill / stretch), frame rate (follow the highest source / 24 / 30), and whether to keep audio — four items in two columns, not one per row;
- The default is **follow the first clip's frame**: everything else scales to the same height and is centred with black bars, nothing gets cropped. Choose "crop to fill" if you'd rather have a full screen;
- Frame rate defaults to the highest among the clips, and can be locked to 24 or 30 — most platforms are 24/30, and locking keeps a stray 60fps clip from bloating the whole file;
- Clips without an audio track get silence, so the mix stays in sync after concatenation;
- "Export project" writes FCP7 XML (`.xml`), which Resolve, Premiere and Final Cut import directly: you get a timeline with your cuts, not a rendered file. JianYing (CapCut's Chinese sibling) won't take a foreign project file — bring the finished video in and cut there;
- "Stitch and save" runs ffmpeg, reports progress as it goes, writes to `output/waxa_stitch/`, registers it in the asset library, and it's ready to publish immediately.

The limit is 20 clips: ffmpeg decodes and re-encodes in one pass, so time grows linearly, and a longer timeline is miserable to drag on a phone anyway.

### 4. Publishing and uploading (optional)

Not everyone needs an exit, so each has a switch under **⚙ Settings** in the top right. Turned off, the menu item, the batch button and the shortcut all disappear together instead of sitting there greyed out.

Settings has two tabs: **General** (hidden folders) and **Publishing** (Civitai / PicList). Once credentials are saved the block folds up into a single "Connected · Change" line — a settings page shouldn't be filled with keys. Click it to edit the token or address again.

In the batch bar the two exits merge into one **Publish…** dropdown: publish to Civitai / upload to PicList, with the disabled one greyed out and a note on where to enable it.

**Civitai publishing** (on by default)

![Civitai publish dialog](https://media.kaerozhi.com/2026/12/cdebb4f7319b460d25bb476c01fe0250.png)

Right-click any asset, or press `P` in the lightbox:

- **Publish to Civitai**: opens the dialog to edit title / description / tags, toggle the metadata switches, test the connection;
- **Quick publish**: posts in the background with the saved defaults, no dialog, result reported as a toast.

Title, description and tags are carried over from the asset info, so there's nothing to retype. Three switches decide what gets written into the PNG:

| Switch | Default | Writes |
|---|---|---|
| Generation parameters | on | the A1111 `parameters` block (steps / sampler / CFG / seed / size / model…) |
| Prompt | on | positive and negative prompt inside that same block |
| Workflow | off | ComfyUI's `prompt` / `workflow`, needed to drag the image back into ComfyUI |

Adding or removing them only touches PNG text chunks; pixels are never re-encoded. Images over 10 MB or not PNG are uploaded as-is (converted to JPEG), with no metadata written.

You need a **Civitai API key** (Full access, including MediaWrite). The token lives with the other exits: paste it under ⚙ Settings, hit "Verify token", and only then can the switch be turned on. The publish dialog only shows which key is in use; it never asks you to re-enter one. The key is stored in `<ComfyUI>/user/default/comfyui-waxa-tools/civitai.json`, or supplied via `CIVITAI_API_KEY`.

**PicList upload** (off by default)

For a local [PicList](https://piclist.cn) host: when a blog post needs an image, you shouldn't have to drag it over by hand again.

- First enable the upload API in PicList under **Settings → Advanced** (default `127.0.0.1:36677`);
- Under ⚙ Settings turn on "PicList upload"; the default address is fine, an upload key is only needed for remote access, and the host ID / config name are optional (empty means PicList's current default target). The switch probes `/heartbeat` first and refuses to turn on if it can't connect;
- Right-click an asset, press `U` in the lightbox, or select several and use the batch bar's "Publish… → Upload to PicList". The links are copied to the clipboard.

Uploads are proxied by the Python side: a browser's cross-origin request can't reach PicList, so the page only sends asset IDs, the backend resolves the real paths from the database and hands PicList the file list in one go — large images are never read into memory or copied a second time.

**Hidden folders** (General settings)

Plugins like Lora Manager dump preview images into `output/.Example` — you can't delete them, but they're in the way. Under Settings → General you can tick directories from the folder tree (subfolders included) and they disappear from the list, paging and counts, while the files stay untouched on disk.

All of this is stored in `<ComfyUI>/user/default/comfyui-waxa-tools/publish_targets.json`. More exits will land in the same place as they arrive.

### 5. Settings and auto-organising the output folder

![Settings](https://media.kaerozhi.com/2026/12/6963907e2e7a31e66280826679410ce2.png)

Moves images and videos in the output folder into subfolders according to a template. Off by default; when on, the server scans every five minutes, with no browser needed.

Template variables: `<base model>`, `<date:yyyy-MM-dd>`, `<finetuned model name>`, `<title:optional>`, `<000x>`, `<seed>`, `<prompt:40>`.

Default template and result:

```
<base model>/<date:yyyy-MM-dd>/<finetuned model name>-<title:optional>-<000x>
Moss/2026-12-10/pornmasterMoss_v1-My Title-0001.png
```

- Only files older than two minutes are touched, so nothing gets moved the instant it's saved;
- Files already in the target folder with a matching name aren't renumbered;
- Protected folders can be set (a whole subtree is skipped), or you can restrict it to the output root only;
- A dry run previews "source → target" without writing anything;
- The asset index is rebuilt incrementally after a move; content hashes don't change, so ratings and tags survive.

### 6. Model Name Extractor

![Node wiring](docs/shots/10-model-name.png)

Builds a complete save prefix straight from a UNet path — wire it into SaveImage's `filename_prefix` and you're done, no string-joining nodes.

```
Krea2/pornmasterv31_Krea2_Turbo.safetensors   →  Krea2/2026-10-17/pornmasterv31
MinimaxH3/minimax_h3_fl2va_pruned_int8.safetensors →  MinimaxH3/2026-10-17/fl2va_pruned
QwenImage21/qwen_image_2.1_bf16.safetensors   →  QwenImage21/2026-10-17/base
```

### 7. Project View & Storyboard Timeline (Waxa Studio)

Switch to **Project View** (`/waxa/projects`) from the header dropdown to organise shots by **Project > Episode > Act > Scene > Clip > Version**, referencing ComfyUI's asset library directly with no duplicate folders.

![Project View: Storyboard Timeline](https://media.kaerozhi.com/2026/12/650395acc5387f3c3eaddfcbc0e59dd3.png)

- **Hierarchy & inline insert**: hover between two clips (or use the mobile rail `+`) to insert an empty placeholder clip, import from the asset library, or split into a new Scene / Act; supports images, videos, and multi-version clip sets.

![Insert between clips](https://media.kaerozhi.com/2026/12/8e1bfe3916f2c781e2a479145a407073.png)

- **Drag reorder & exact move/copy**: drag clips with live between-clip drop indicators, or move/copy single or batch clips to exact `Act / Scn / Clip` slots, including dragging to/from the Archive section.

![Move to exact Act/Scn/Clip](https://media.kaerozhi.com/2026/12/aaa4e8c782fb95a04ad8b3b2f0ead419.png)

- **Native-aspect trim preview & continuous playback**: inspect and trim clip in/out points in native aspect ratio, or launch full-width sequential playback by Scene, Act, or full Episode with an interactive playlist.

![Storyboard sequence player](https://media.kaerozhi.com/2026/12/56033c5b02a88f580ca621faafaef675.png)

- **Aspect ratio presets & NLE export**: switch project aspect ratios (`16:9`, `9:16`, `4:3`, `3:4`, `1:1`) and export rendered MP4, **Resolve / Premiere XML**, or **Jianying (CapCut) Draft**.

- **Agent integration (optional)**: the backend has no built-in AI chat or generation interface and keeps no separate model config. External agents reach it through the running service's HTTP+JSON API (endpoint list and auth in `skills/waxa-studio/SKILL.md`), or via the optional stdio MCP server `mcp_server.py` (`python mcp_server.py --db <waxa_studio.db> [--output-dir <output>]`) for MCP-compatible agents.

![Storyboard export options](https://media.kaerozhi.com/2026/12/9d23bdc63b5d0db1e2084b499cb16d1c.png)

### 8. Save Image / Video to Waxa Project Nodes

![Save Image to Waxa Project node](https://media.kaerozhi.com/2026/12/c5fc70a86e2f20f945c06ea442398501.png)

Drop-in replacements for ComfyUI's built-in Save Image / Save Video nodes:
- Keep `filename_prefix` (wireable), `embed_workflow`, and official video format/codec options;
- Toggle **Save to Project** to pick or create a Project & Episode, target an exact `Act · Scn · Clip` slot (`Update` as new version or `Insert` shifting existing clips), and optionally output directly to `Output/Projects/<Project>/<Episode>/Act01_Scn01_Clip001_<Title>_v1`.

The rules: strip known extensions, strip trailing quantisation segments (`int8` / `fp8` / `bf16` / `convrot`…), strip prefixes that just repeat the folder name. Words that change a model's identity — `pruned`, `turbo`, version numbers — are deliberately kept.

`shorten=yes` keeps only the first word, `no` keeps everything. If one folder holds several models sharing a prefix (say the seven `Moody*` under Krea2), you must use `no`, otherwise they all collapse to the same name.

## Installation

```bash
cd <ComfyUI>/custom_nodes
git clone https://github.com/kaerozhi/ComfyUI-Waxa-Tools.git comfyui-waxa-tools
```

Restart ComfyUI and the nodes appear under the `Waxa Tools` category. There are no extra pip dependencies — publishing uses ComfyUI's own `aiohttp` and Pillow.

The asset browser needs the asset system switched on:

```bat
python main.py ... --enable-assets
```

This is a **hard requirement**, not a suggestion: only `--enable-assets` turns on ComfyUI's `/api/assets` and registers files on disk as assets with UUIDs. Without it the home page and lightbox thumbnails still render, but the list is empty and there's nothing to hang ratings and tags on — the manager says so plainly ("asset system is off"). The Model Name Extractor node is unaffected and works on its own.

The first launch scans `output` / `input` / `models` in the background; the asset count climbs from zero, no restart needed.

After upgrading, hard-refresh once with `Ctrl+F5`. Front-end scripts are named after the version, so a normal refresh avoids stale caches anyway.

## Phone / tablet

ComfyUI can already serve a LAN by itself; it just listens locally by default. One flag at launch is all it takes, and the plugin needs no changes — same port, same asset library:

```bat
python main.py ... --enable-assets --listen
```

`--listen` with no argument means `0.0.0.0,::` (all IPv4 + IPv6 interfaces) on the usual port 8188. Open `http://<your-lan-ip>:8188/waxa/assets` in a phone browser and you have the full asset manager.

- Windows Firewall asks on the first launch — tick "Private networks", otherwise the phone reaches the router but not the app;
- The address bar may show `https://` instead of `http://`: mobile browsers upgrade the scheme on their own, while a local setup has no SSL certificate, so you get a blank page, a "can't establish a secure connection" error, or an endless spinner. **Change `https` to `http` by hand** — nothing else needs touching;
- ComfyUI has no authentication. Anyone on the same Wi-Fi who opens the address can browse your library, run workflows and delete files. Fine at home; don't pass `--listen` on a company or public network.

The UI has a dedicated phone layout: two-column thumbnails, the search box on its own row, a horizontally scrolling batch bar, always-visible checkboxes (no hover on touch), swipe paging in the lightbox with no keyboard hints, full-screen dialogs, and 16px inputs so iOS doesn't zoom on focus. Scrolling down folds the title bar away leaving just the toolbar; scrolling back up brings it in again.

Errors from publishing, proxies, port checks and the API list are in [docs/troubleshooting.md](docs/troubleshooting.md) (Chinese).

## Version

- **0.9.3** 22-frame continuous long-take splicing + large-library timeout, batch-archive & rapid-rating fixes:
  - **22-frame long-take workflow**: upgraded `splice_overlap_frames` default from `1` to `22` frames; added `extract_long_take_tail` API and shot-detail long-take strip to extract the previous clip's trailing 22 frames as a reference video for continuous motion/style/audio; storyboard playback, MP4 stitch, and NLE export auto-trim overlap frames; updated `skills/waxa-studio/SKILL.md` & `SKILL.en.md`.
  - **Eliminated large-library `signal timed out`**: excluded ephemeral `temp` root from `waxa_assets_mv._roots_signature()` (stopping 8188/8199 infinite 180k-row MV rebuild ping-pong and WAL bloat); rewrote `_compute_duplicate_groups()` as a single-pass CTE (16.3s → ~1.2s) with stale-while-revalidate background refresh; stopped rating/tagging/category edits from wiping the duplicate cache; collapsed frontend rating from 4 sequential HTTP calls into 1 atomic `POST /waxa/assets/batch` (4–13 ms).
  - **Fast single-transaction batch archive & no re-import**: added atomic `_batch_delete_sync()`, indexed `_same_path_siblings()` (150s → 1.5 ms for 50 items), and `waxa_assets_mv.delete_mv_rows()` in-place MV pruning; archiving (`delete_file=False`) now preserves live `asset_contents` rows matching ComfyUI native semantics, and `waxa_output_watcher.py` startup uses fast `restore_missing_records()` so archived files are never re-imported.
  - **Zero dropped ratings in lightbox `0–5` rapid rating**: deferred rating-dependent `fetchPage(1)` until lightbox close so `current.items` never shifts under the cursor, bound keyboard shortcuts to `displayedAsset`, and queued rapid re-ratings via `ratingQueued`.
- **0.9.2** Smart library auto-tagging, Eagle-style CIELAB color & content-rating filters, real-time `watchdog` output watcher (`waxa_output_watcher.py`), MV v3 self-heal, and unified full-screen lightbox / click-to-edit / shared `web/waxa/asset_gen_view.js` across Assets and Storyboard.
- **0.9.1** Episode asset parity, bulk transfer/montage/stitch & `tela` MP4 metadata support: extracted shared `mountStudioAssetsSection` so episode assets match project assets (masonry, category pills, hover-reveal checkboxes, unified right-click/`⋯` menus, and inline batch bar); added batch move/copy, `编辑 ▾` (image montage / video stitch) and `文件 ▾` (load workflow) to project & episode bulk toolbars; fixed `WaxaSaveAudioToProject` UI wrapper (`ui.SavedAudios`); added episode badges & direct episode navigation to Asset Detail's "所属项目"; added `_extract_comment_json()` in `read_generation_meta()` to parse `tela` MP4 `comment` JSON metadata (prompt, model, seed, steps, sampler).
- **0.9.0** Unified Assets / Studio Assets / Load Nodes & large-library responsiveness: added 6-category purpose classification (`character`, `prop`, `scene`, `storyboard_ref`, `style_ref`, `poster`) across `/waxa/assets`, unified right-click / `⋯` menus, theme-contrasting menus, and hover-reveal checkboxes with inline batch bar (`版本 ▾`: merge version set vs asset collection, batch rate/tag/download) replacing the old new-tab popup; added `"无项目（全部资产）"` free-search asset mounting to `WaxaLoadProjectAsset/Audio/Video`; fixed standalone output-dir detection, added `< 20 ms` `waxa_assets_mv.try_sync_delta()` incremental projection sync (eliminating 8s full-table fallback), parallelized version-set metadata writes, and added standalone `/waxa/assets/stats` live auto-refresh.
- **0.8.10** Studio & episode asset scoping (`episode_id`), cross-project/episode asset move & copy (`studio_assets` + `episode_home`), FCP7 XML embedded video audio track export, and synchronized Agent Skill docs (`skills/waxa-studio/SKILL.md` / `SKILL.en.md`).
- **0.8.9** Shot `finalized` lock, `agent_feedback` revision notes, and storyboard timeline keyboard shortcuts.
- **0.8.5–0.8.8** Save-node prefix token expansion (`%date:...%`, `%Node.widget%`), standalone shared ComfyUI user-dir config, prompt extraction fixes, and local asset DB registration.

- **0.6.13** Images from one run group themselves into a version set. The signal is the run itself: every asset in the library carries the `job_id` of the execution that produced it, so all takes of a `batch_size` share one id and differ by a few milliseconds, while separate runs never collide — no need to read the workflow or parse the PNG, and changing the `SaveImage` prefix does not matter. The `_00001_` counter is stripped before comparing, and two `SaveImage` nodes inside one run, each writing its own prefix, form two groups rather than one mixed bag. A new "Same-batch grouping" block in settings shows how many groups are still unlabelled (`2 · 3` style), "Group now" handles the last 15 minutes, and "Group automatically after a run" is on by default. Grouping is idempotent: the set id is derived from `job_id` plus the name prefix, so rescanning cannot create a second set, and a batch you already arranged by hand is left alone. Opening the library sweeps recent batches first, so running in ComfyUI and then coming over to look usually means it is already grouped; while the page is open it keeps watching — the workspace tab uses `execution_success`, but the standalone page has no ComfyUI shell and that event is unicast to the tab that queued the prompt, so it watches the broadcast queue status instead: busy to idle means a run just finished. Turn the checkbox off to keep new batches as loose assets and group them yourself.
- **0.6.12** "Group as versions" no longer looks only at the tiles you clicked. The grid shows one tile per set, so clicking a multi-take tile plus a lone image means "add this image to that set", and clicking two such tiles means "unite these two sets". Every member of the sets involved is now collected first and numbered afterwards: a fold-in is n+1, a union is n+m, and the takes you did not click no longer end up orphaned on a set of one (which is why you saw two versions instead of three). Folding into an existing set keeps its hand-picked main instead of letting "newest wins" demote it; only a union or a brand-new group re-picks the main by date.
- **0.6.11** Two fixes. Grouping a selection did nothing on screen: the metadata write was fine, the line after it was not — `say()` is a local function inside each dialog, so the module-level version code could not reach it and threw, which killed the rest of the routine: no message, no refetch, selection still there. It now reports through the view's own status row and reloads the page it is on. Second, "leave this set" moved off the grid tile to a small `×` in the corner of each take in the detail strip — the grid shows one tile per set, so a single take only exists there. Dropping the main take promotes the newest remaining one, otherwise the set would vanish from the merged view.
- **0.6.10** Version sets: several takes of the same thing, browsed as one. The "Versions…" menu only lights up when the selection is all one kind (all images, all clips, all audio); "Group as versions" numbers them by creation time and makes the newest the main one — deliberately not called "latest", because a re-run can be worse and you may want to keep using the old take; the main one can be changed any time from the strip at the top of the detail page. The grid merges sets by default, one tile per set, badged `multi-take v2`; switch the filter off to see every take. The detail page's version strip switches takes live: name and picture follow immediately.
- **0.6.9** Fixes the missing "File…" menu in the batch bar shipped in 0.6.8: a dropdown wrapper starts with `hidden` and is only shown when something clears it — "Edit…" and "Publish…" were cleared later, "File…" never was, so it existed in the code but had been `display:none` since the day it was built. It is now made visible at creation, and its four entries (move to folder…, download as zip, archive, delete including file) work on desktop and phones; the download and the move dialog were exercised end to end. Frontend only: `Ctrl+F5`, no restart.
- **0.6.8** Fixes "the same video shows up twice": the cause was never the list but the write — the export node's `filename_prefix` defaulted to lowercase `video/ComfyUI` while the directory scanner registers the real folder name `Video/`, and the library's unique path index is case-sensitive, so one file legitimately owns two content rows and two records. The default and the workflow templates under `tools/wf` now use `Video/`, so new pairs stop appearing; the rows already in the library are folded together by "Settings → General → Duplicate records": tags and rating move to the record kept (the winner already prefers one carrying metadata), the extra rows go, content rows nobody points at are marked missing, and nothing on disk is touched. Checked file by file across the merge: 665 rated files and 108,077 file-tag pairs, not one lost. The list had already been hiding the extras on its own, so you were never shown the pair twice before merging. Also in this version: the detail page shows the absolute file path with a copy button; the batch bar grew a "File…" menu (move to folder…, download as zip, archive, delete including file); video details open large the same way pictures do; `M` moves from the detail page; and the CivitAI video publish button stays disabled — it has no public API for creating video (upload_image refuses video, create_post only fetches allowlisted hosts, the REST surface has no create semantics), so the button says why instead of failing.
- **0.6.7** The lightbox is collapsible on phones: tap the picture and the info panel folds down to a strip (title, count and the five stars kept, a small grab handle on top hinting it's still there); tap again to restore. The arrow buttons are gone on phones, and swipe paging now works anywhere on the screen. There's a counter-intuitive catch here: a 2.33:1 panorama on a 390px screen is only 162px tall, so merely folding the panel away makes the picture no bigger at all — width is the limit, not height. So the enlarged view now fills the available height and lets you drag sideways to look around, paging only once the picture has run out at the edge — the same rule as wheel-browsing large images on desktop. Paging resets the horizontal offset so the next picture starts at its left edge.
- **0.6.6** Clicking the "Waxa Asset Manager" title now returns to the manager's default view: search box, the three metadata / workflow / prompt checkboxes, the date range, tags, all four dropdowns (sort, rating, source, type) and the folder selection reset, back to page one, selection cleared. It only touches the view, never the files on disk. In 0.6.5 I read this as "jump back to the ComfyUI main UI", which was wrong; this restores the intent.
- **0.6.4** Fixed crop handles and thumbnails poking through the output settings form: the panel used to share a stacking context with the clips' range inputs, playhead and handles, so the higher z-index handles drew on top of the form. The panel is lifted to the outermost layer, and opening settings now gives back some preview height (30vh on desktop, less in short windows) so the form isn't squeezed into a ~100px slit.
- **0.6.3** Every clip on the timeline gets a first-frame thumbnail (one frame painted into the element, rather than keeping 20 decoders alive) so you can tell which is which at a glance; "＋ add video" became a thumbnail-sized dashed block aligned with the image row instead of trailing the text; output settings are four columns on desktop and two on phones.
- **0.6.2** The stitching editor gained add / remove / positioning: press and drag sideways on a clip to move the playhead (continuously across clips), ▶ plays from there to the end, and the hidden "restart from the beginning" is gone; the × at the right of a header deletes a clip, the "＋ add video" block at the end of the strip opens a searchable picker (clips already on the timeline are greyed out); reordering moved to the header so the clip body is left to positioning; output settings are two columns and no longer one-per-row on phones.
- **0.6.1** The stitching editor became a horizontal timeline: clips run left to right and scroll sideways (swipe on a phone, auto-follow during playback), the window widens to 1360px on desktop; a transport was added (▶ play from the playhead to the end and return to the start, ⏮ back to the start, a "position / total length" clock) with a playhead tracking along the timeline; the video's own control bar was removed (it showed a single file's duration, which misleads).
- **0.6.0** "Stitch into one video": 2–20 clips, preview on top and timeline below, reorder by dragging, in / out points by dragging the ends (the picture follows while you drag), output settings overlaying the timeline (follow the first clip / 480p / 720p / 1080p, letterbox / crop / stretch, frame rate following the highest or locked to 24/30, keep audio or not); exports FCP7 XML for Resolve / Premiere / Final Cut. Clips without audio get silence, frame rate and frame size are unified, then concatenated.
- **0.5.7** Fixed "the five stars at the top of the detail page stay grey after rating with the number keys": keyboard and mouse clicks now take the same rating path, stars recolour immediately, and fall back to the real value if the write fails; paging while sorted by rating keeps the stars in sync with the current image.
- **0.5.6** Asset details support wheel paging (scroll over the image to page, prefer scrolling the text while there's text left), so your right hand browses and your left hand rates with the number keys; shortcut hints moved below the bottom buttons and hidden on phones; "Quick publish to CivitAI" is shortened to "Quick publish" on phones, unchanged on large screens.
- **0.5.4** The filename, stars, Archive and Delete moved from the overlay footer into the top of the panel (that absolutely positioned footer used to sit on top of the panel text on phones and tablets); "asset info" and "generation data" became sibling headings; in the narrow lightbox the image no longer pushes the panel off the bottom of the screen.
- **0.5.3** The search box lost its "filename / tags" selector: one input matches filename, tags, title and description (all substring matches, partial words are fine), and the "Search" button no longer wraps to two lines; asset details keep a one-click "Quick publish to CivitAI" that asks for nothing; "remove asset record / remove record" and friends are all called "Archive" now — right-click menu, batch bar, confirmation dialogs and toasts agree.
- **0.5.2** Phone and lightbox fixes: marquee selection is mouse-only (a finger drag no longer selects a swath or pops the batch bar); batch inputs and date fields line up at 30px (40px on phones); the pager no longer wraps to two lines, and the total count is hidden on narrow screens leaving just the pager; the lightbox uses the lightweight generation data (710KB → 3.3KB per image) and every request has a 20s timeout, so "reading" can't hang forever; swipe and arrow paging animate in the right direction; phones get a thumb row: 0–5 stars, archive, delete (anything needing typing stays on the desktop).
- **0.5.1** Accent colour changed to parrot green `#008E59`; buttons and inputs unified at 30px (40px on phones); the four phone toolbar actions are equal width and fill the row; the filter panel and lightbox info panel align their side margins; fixed the first checkbox row in dialogs collapsing into vertical text.
- **0.5.0** Phone and LAN: two-column thumbnails, search on its own row, horizontally scrolling batch bar, always-visible checkboxes, swipe paging in the lightbox, full-screen dialogs, 16px inputs; the title bar folds away on scroll and returns on the way up. README documents `--listen`.
- **0.4.4** Montage gained "output long edge" and "border"; "Quick edit" renamed to "Edit…"; select all and clear selection sit side by side; fixed settings buttons rendering as `[object HTMLButtonElement]` (that's why the test button did nothing).
- **0.4.3** Settings split into "General / Publishing" tabs, with hidden folders (list, paging and counts all respect it); the two exits merged into a "Publish…" dropdown in the batch bar, and saved credentials fold up; "select all" added; fixed dropdowns being clipped by the dialog.
- **0.4.1** Montage lays out by proportion: each row fills the canvas, no gaps or letterboxing, the widest image takes a row of its own; the batch entry moved into "Edit…".
- **0.4.0** "Stitch into one image" after a multi-select: 2–9 images, automatic or fixed rows and columns, adjustable gap and background, optional per-cell asset titles and a headline; the result lands in `output/waxa_montage/` and is registered automatically.
- **0.3.10** Deleting assets no longer jumps back to page 1 (only steps back when the page is emptied).
- **0.3.9** README gained the right-click overview, moved into "Why it exists"; first PicList mention links to the project; Civitai publish and auto-organise screenshots replaced.
- **0.3.8** The Civitai token moved from the publish dialog to ⚙ Settings, verified before enabling like PicList; the dialog only reports the current key state and offers "open settings…".
- **0.3.7** "Upload to PicList" (right-click / `U` / batch), with separate switches for publishing and uploading under ⚙ Settings; the count under the title split into library-wide numbers while the pager shows the filtered total; removed a stray horizontal scrollbar at the bottom of dialogs and fixed stylesheet caching.
- **0.3.5** Marquee selection, accent-coloured batch bar, lightbox shortcuts; asset info (title / description / tags) moved above the generation data and carried into Civitai publishing.
- **0.3.4** Batch actions: rate, add tags, archive, delete with files.
- **0.3.3** The asset manager became a standalone page, so refreshing no longer reloads all of ComfyUI; workflows can be sent straight into the open ComfyUI tab.
- **0.3.2** Tab name and icon, position kept across refreshes, instant stars, optional deletion of the file.
- **0.3.1** Flat top bar, remembered filters, tag autocomplete, video cards showing duration and resolution.
- **0.3.0** First asset browser: masonry grid, lightbox generation data, folder tree, ratings and tags, sidecar index, auto-organise.

<details>
<summary>Earlier versions</summary>

`0.2.5` quick publish to Civitai (posts in the background). `0.2.4` fixed a type error in the connection test. `0.2.3` split the connection test into a local precheck and a Civitai request. `0.2.2` hard timeouts on the connection test, three metadata switches in the publish dialog. `0.2.1` fixed duplicate insertion in the right-click menu. `0.2.0` publish to Civitai from the asset view's context menu. `0.1.0` the first node, Model Name Extractor.

</details>

## License

MIT
