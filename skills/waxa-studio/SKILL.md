---
name: waxa-studio
description: 通过 HTTP+JSON 或 stdio MCP 对接 Waxa Studio 的素材库、项目、角色/场景/道具资产、分集与分镜时间轴、剧本导入、文档占位槽位、工具（工作流/LoRA）解析与目录对账。当 Agent 需要检索生成素材、查看项目生产缺口、导入剧本、把生成结果回写到分镜、或解析可用工作流与 LoRA 时使用。Operate Waxa Studio's asset library, projects, studio assets, episode/storyboard timeline, script import, document slots, tools/resolve and reconciliation over HTTP+JSON or stdio MCP.
---

# Waxa Studio Agent 对接 Skill

Waxa Studio 是与 ComfyUI 配套的**生成后整理、项目组织、分镜编排与发布工作台**。外部 Agent 负责构思、编剧与驱动 ComfyUI / 外部媒体生成；Waxa Studio 在 ComfyUI 素材库（`comfyui.db` + `waxa_asset_flags.db`）之上，用 SQLite 项目库（`waxa_studio.db`）保存关系型项目图：项目 → 分集 → 幕/场景/分镜 → 资产版本、文档槽位、音频 cue、成片（Cuts）。

后端**不内置** AI 聊天或生成接口，也不维护独立模型配置。Agent 只有两条接入路径：

1. **运行中服务的 HTTP+JSON 接口**（嵌入 ComfyUI 或 standalone 服务）。
2. **可选 stdio MCP 服务器** `mcp_server.py`，直接读写项目库，供支持 MCP 的 Agent 调用。

## 1. 接入地址与鉴权

### 1.1 基础地址

- 嵌入 ComfyUI：`http://127.0.0.1:8188`
- Standalone 服务：`http://127.0.0.1:8199`（端口可用环境变量 `WAXA_PORT` 覆盖；启动 `python standalone.py --port 8199 --output-dir <Output>`）

所有接口路径前缀为 `/waxa`。媒体文件通过 `/waxa/media/file?id=<asset_id>` 与 `/waxa/media/thumb?id=<asset_id>&w=320` 读取。

### 1.2 鉴权规则

- **本机回环**（`127.0.0.1` / `localhost`）请求默认绕过局域网鉴权，可直接调用。
- **非回环 / 局域网**调用需先完成安全码登录：
  1. `GET /waxa/auth/status` → `{ "authenticated": bool, "local": bool, "session": {...}? }`；未认证时 `authenticated=false`。
  2. `POST /waxa/auth/login`，JSON `{ "code": "<安全认证码>", "label": "<可选设备名>" }`，成功返回 `{ "ok": true, "session": {...}, "next": "..." }`，并在响应中写入 HttpOnly Cookie `waxa_session`。
  3. 后续请求携带该 Cookie；浏览器来源的写操作还需带 `X-Waxa-CSRF` 头做来源校验。
- 没有独立的“访问码请求头”：API 凭证就是登录后的会话 Cookie。回环调试时无需登录。
- MCP stdio 路径直接打开本地 DB 文件，不经过 HTTP 鉴权。

### 1.3 通用约定

- 读接口多为 `GET`，参数走 query；写接口多为 `POST`，JSON body（少量删除为 `DELETE`）。
- 错误返回 `{ "error": "<code>", "message": "..." }`；资源缺失为 404，入参非法为 400。
- 本地资源 ID（项目/分集/分镜/资产/槽位/cue 等）是 `prefix_hex8` 形态；ComfyUI 素材 ID 是 UUID，二者不可混用。
- 写接口普遍按 `action` 字段分发子动作；`dry_run=true` 只预览不落库。

## 2. 素材检索与详情（`/waxa/assets/*`）

### 2.1 检索素材

`GET /waxa/assets/query`

| 参数 | 说明 |
| --- | --- |
| `media_type` | `all`（默认）/ `image` / `video` / `audio` |
| `q` | 全文检索（名称 / 标题 / 描述 / 标签） |
| `tags` | 逗号分隔标签，与检索条件 AND |
| `rating` | `all`（默认）/ `none` / `1`–`5` |
| `version` | `all`（默认）/ `any` / `main`（主版本）/ 具体版本集名称 |
| `sort` | `generated`（默认）/ `created` / `name` / `size` / `rating` |
| `order` | `desc`（默认）/ `asc` |
| `limit` | 1–200，默认 60 |
| `offset` | 分页偏移，默认 0 |
| `after` / `before` | 按生成日期区间过滤 |
| `folder` / `folder_recursive` | 目录过滤；`folder_recursive=1` 递归子目录 |
| `has_meta` | `1` 仅返回带元数据的素材 |
| `search_field` | `tag` / `name`；缺省跨名称/标题/描述/标签 |

`q` 检索语法：

- **OR**：用 ` OR ` 分隔，如 `cat OR dog`。
- **AND**：同一组内多个 token 用空格、逗号或 `+` 分隔，如 `red hood`。
- **排除**：token 前缀 `-` 或 `!`，如 `-nsfw`。
- **同 token 备选**：用 `|` 分隔，如 `cat|kitten`。

### 2.2 素材详情与辅助查询

- `GET /waxa/assets/meta?id=<asset_id>&light=1` — 读取提示词、工作流、引用资源、尺寸、评分、标题、描述、标签等；`light=1` 只返回轻量字段。
  - 返回的 `prompt` / `negative_prompt` 取用户侧提示词：增强器拼接的系统/角色指令、画布上孤立未接线的系统面板不作为主提示词；闭合的 `think` 推理块会被剥离。纯反推/扩写工作流若静态图中未保存用户词，提示词可能为空。
- `GET /waxa/assets/tags` — 全部标签及计数。
- `GET /waxa/assets/durations?ids=<a,b>` — 视频/音频时长。
- `GET /waxa/assets/versions?id=<asset_id>` — 同一素材的版本集。
- `GET /waxa/assets/stats` / `GET /waxa/assets/folders` / `GET /waxa/assets/batches?min=2` / `GET /waxa/assets/duplicates`。
- 写操作（嵌入模式可用；standalone 只读侧返回 `not_supported`）：`POST /waxa/assets/delete`、`/waxa/assets/move`、`/waxa/assets/batch`、`/waxa/assets/duplicates/merge`、`POST /waxa/assets/index`、`GET /waxa/assets/index/status`、`POST /waxa/assets/scan`。

> 说明：当前素材库标签/评分/标题描述的回写走素材批量或项目资产接口，**不存在** `/waxa/assets/tag`、`/waxa/assets/rate` 这类独立端点。

## 3. 项目、分集与生产缺口（`/waxa/projects/*`）

### 3.1 列表与选项

- `GET /waxa/projects/list?include_archived=0` → `{ "projects": [ { "id", "title", "name", "episode_count", "shot_count", "asset_count", ... } ] }`（同时带 `episodes`/`clips`/`resources` 兼容别名）。
- `GET /waxa/projects/choices` — 节点下拉用项目选项。
- `GET /waxa/projects/episode_choices?project=<pid>` — 分集选项；加 `structured=1` 返回 `items`。
- `GET /waxa/projects/asset_choices?project=<pid>&episode_id=<eid>&structured=1&media_kind=image|video|audio` — 项目资产（角色/场景/道具/风格参考等）选项。`episode_id` 为空只返回项目公用资产；传入单集 ID 时返回“项目公用 + 该单集资产”。
- `GET /waxa/projects/audio_choices?project=<pid>&episode_id=<eid>` — 音频资产选项，单集过滤规则同上。

### 3.2 读取项目与生产计划

- `GET /waxa/projects/get?id=<pid>&episode_id=<eid>&view=summary|brief|light&include_archived=0`
  - 完整项目视图（分集、项目资产、文档、选中分集的分镜）；`episode_id` 可省略以懒加载；`view=summary/brief/light` 返回精简摘要。
- `GET /waxa/projects/summary?id=<pid>` — 项目摘要。
- `GET /waxa/projects/plan?project_id=<pid>|id=<pid>&episode_id=<eid>` — 单集生产计划：缺失的文档插图/媒体槽位、空分镜、引用资产的本地路径、音频 cue。
  - `&scope=workspace` 返回**整个项目**的工作区计划（跨所有分集的缺口与资产路径）。

> 旧版文档里的 `/waxa/projects/production_plan` 已更名为 `/waxa/projects/plan`。

### 3.3 创建 / 更新 / 删除项目

- `POST /waxa/projects/create` — JSON `{ "title" | "name", ... }`。
- `POST /waxa/projects/update` — `{ "id", ... }`。
- `DELETE /waxa/projects/delete?id=<pid>`。

### 3.4 项目 / 单集资产管理（`/waxa/projects/assets`、`/upload_studio_asset`）

- `POST /waxa/projects/assets`，JSON body 含 `project_id`，按 `action` 分发：
  - `create` / `update` — 新建或更新设定资产（`type`、`name`、`summary`、`appearance_prompt`、`active_asset_id`、`parent_id`、`episode_id`、`lifecycle`）。`episode_id` 为空表示项目公用资产，填入则仅该单集可见。
  - `add_version` / `remove_version` — 为设定资产追加或移除版本。
  - `group` / `set_default` / `merge` — 合并为多版本或归组为父子集合并指定默认子资产。
  - `move` / `copy` — 跨项目或「项目公用 ↔ 指定单集」移动/复制资产（传 `studio_asset_id`、`target_project_id`、`target_episode_id`）。
  - `bulk_type` / `bulk_delete` / `delete` / `delete_file` — 批量改类或删除记录/媒体文件。
- `POST /waxa/projects/upload_studio_asset` — multipart 上传本地图片/视频/音频直接创建设定资产（字段：`project`、`episode_id` 可选、`type`、`name`、`file`）。

## 4. 剧本导入与分镜编排（`/waxa/projects/shots`、`/import_script`）

### 4.1 导入剧本

`POST /waxa/projects/import_script`

```json
{ "project_id": "...", "episode_id": "...", "text": "..." }
```

- 文本字段为 `text`（兼容旧名 `script`）。
- 接受 Markdown 表格、竖线分隔行或结构化标题；列头可含 `Act / Scene / Clip / Title / Prompt / Seconds / ShotSize / Refs`。按解析结果批量创建空占位分镜。

### 4.2 分镜写操作

`POST /waxa/projects/shots`，body 公共字段 `project_id`、`episode_id`，`action` 取值：

| action | 用途 |
| --- | --- |
| `create` | 新建分镜 |
| `update` | 更新分镜元数据（标题、提示词、时长、景别、参考资产、`finalized`、`agent_feedback` 等） |
| `add_version` | 给分镜追加一个生成版本 |
| `reorder` | 调整时间轴顺序 |
| `move` / `copy` | 跨位置或跨项目/单集移动、复制分镜 |
| `delete` / `delete_batch` | 删除单个 / 批量分镜 |
| `archive_batch` | 批量归档 |
| `finalize_batch` | 批量设置/取消定稿锁（`finalized`: `true` / `false`） |
| `merge_versions` | 合并版本 |
| `split` | 拆分分镜 |
| `dissolve_group` / `archive_group` / `delete_group` | 解散 / 整组归档 / 删除场景或幕组 |
| `replace_asset` | 替换分镜引用的资产 |
| `link_long_take` / `unlink_long_take` | 绑定 / 解除长镜头组（默认 `splice_overlap_frames=22`） |
| `extract_long_take_tail` | 从前镜截取结尾 `splice_overlap_frames` 帧（默认 22 帧，含同步音轨）生成参考视频并返回 `path` / `asset_id` |

> **定稿锁与返修意见**：读取分镜或 `plan` 时，若 `finalized=true`（已定稿），Agent **禁止自动覆盖或重绘该分镜**；若存在非空 `agent_feedback`（用户修订意见），应优先按该意见修改提示词并追加新版本。

## 5. 文档与占位槽位（`/waxa/projects/documents`）

`POST /waxa/projects/documents`，`action` 取值：

- `create` — 新建灵感笔记 / 章节 / 剧本 / 大纲（`kind`: `note` / `chapter` / `script` / `outline`）。
- `update` / `delete`。
- `create_slot` — 在文档内插入插图 / 视频 / 音频占位槽位（`kind`: `image` / `video` / `audio`，可带 `prompt`、`ref_asset_ids`）。
- `update_slot` / `delete_slot`。
- `promote` — 把文档/槽位提升为项目资产。

把外部生成的文件回写到槽位：先在素材库登记本地文件，再把 `asset_id` 绑定到槽位（HTTP 侧走资产登记 + 槽位更新；MCP 侧用 `fill_document_slot`，见第 10 节）。

## 6. 工具注册表与工作流 / LoRA 解析（`/waxa/tools/*`）

为项目/分集生成图、视频、音频前，**先查工具注册表**，不要硬编码工作流或 LoRA。

### 6.1 解析有效工具

`GET /waxa/tools/resolve?capability=<cap>&project_id=<pid>&episode_id=<eid>&asset_ids=<sa1,sa2>`

- `capability`：`image_gen` / `image_edit` / `video_gen` / `video_edit` / `audio_gen`（接受常见别名如 `txt2img`、`img2img`、`i2v`、`t2v`，会归一化）。
- 继承优先级：**分集 > 项目 > 全局 > 优先级最高的启用工作流**。
- 返回结构：

```json
{
  "ok": true,
  "capability": "image_gen",
  "selected_workflow": { "id", "file_path", "file_format", "base_model", "slots", "cover_path", ... },
  "workflow_source": "episode|project|global|priority_default",
  "priority_candidates": [ /* 排序后的候选工作流 / 远程 API */ ],
  "default_loras": {
    "accel": [], "accel_source": "...",
    "style": [], "style_source": "...",
    "function": [], "function_source": "..."
  },
  "character_recipes": [ /* 按 selected_workflow.base_model 过滤 */ ]
}
```

- `character_recipes` 仅保留与所选工作流 `base_model` 匹配的角色 LoRA（含 `trigger_words` 与权重）；未手动钉选时，从角色参考图的 ComfyUI 生成元数据自动提取。
- 远程 API 类型候选携带 `endpoint_url` / `api_model` 等字段。

### 6.2 其他工具接口

- `GET /waxa/tools/list?capability=<cap>` — 按优先级列出全部已扫描工作流与远程 API。
- `GET /waxa/tools/loras?category=<...>&base_model=<...>` — 分类 LoRA；`category` 为 8 个单层分类之一：`action` / `art` / `characters` / `edit` / `nsfw` / `realistic` / `semi_realistic` / `turbo`。
- `GET /waxa/tools/cover` / `/waxa/tools/lora_cover` — 封面图。
- `GET/POST /waxa/tools/bindings` — 各作用域（全局/项目/分集）对能力的工作流与 LoRA 绑定。
- `GET/POST /waxa/projects/asset_recipes?studio_asset_id=<sa>` — 角色 LoRA 配方；`POST` `action`：`save` / `delete` / `extract`（从参考图元数据提取并保存）。
- 写操作：`POST /waxa/tools/settings`、`/waxa/tools/scan`、`/waxa/tools/save`、`/waxa/tools/reorder`、`/waxa/tools/delete`、`/waxa/tools/loras/scan`、`/waxa/tools/bindings`。

## 7. ComfyUI 节点集成

在 ComfyUI 工作流中为 Waxa 项目接入以下节点（分类 `Waxa Tools`）：

**加载节点**

- `WaxaLoadProjectAsset` — 绑定项目角色 / 场景 / 道具 / 风格参考，输出参考图与 `project_name`。
- `WaxaLoadProjectAudio` — 绑定语音参考 / 台词 / BGM / 音效。
- `WaxaLoadProjectVideo` — 绑定参考视频（输出参考帧、参考音轨与视频）。
- 三个加载节点的资产面板均提供“归属”选择：项目公用或指定单集；指定单集时同时列出公用资产与该集私有资产。节点执行按选中的 `studio_asset_id` 解析媒体，不依赖当前归属过滤。

**保存节点**

- `WaxaSaveImageToProject`
- `WaxaSaveVideoToProject`
- `WaxaSaveAudioToProject`

保存节点把输出写入 ComfyUI 输出目录并登记进素材库，可选直接挂到项目时间轴。项目内保存路径形如：

```
Output/Projects/<Project>/<Episode>/ActXX_ScnXX_ClipXXX_<Title>_vN.ext
```

保存节点的目标项目支持 `__auto__`（沿用当前项目/分集）；`filename_prefix` 支持 ComfyUI `%date:...%` 与 `%Node.widget%` 占位符展开并自动校验保留字符；标题、描述、附加标签可随节点参数写入资产元数据。

## 8. 音频 cue 与分集元数据

### 8.1 音频 cue

`POST /waxa/projects/audio_cues`，`action`：

- `create` — `{ project_id, episode_id, scope_type: episode|act|scene|shot, scope_key, role: bgm|sfx|dialogue, title, asset_id }`。
- `delete` — `{ project_id, cue_id }`。

### 8.2 分集与成片

- `POST /waxa/projects/episodes` — `action`：`create` / `update` / `update_publish` / `save_publication` / `delete_publication` / `delete`；可更新封面裁切比例、简介、标签与成片。
- `POST /waxa/projects/cuts` — 成片管理：`create` / `scan` / `scan_preview` / `confirm_scan` / `delete` / `set_active_version`（`scan` 扫描分集目录内任意音视频并按 BGM / 台词 / 音效分类确认）。
- `POST /waxa/projects/clips` — 向分集追加片段。

## 9. 目录同步、对账与文件名规整

若文件在 `Output/Projects/<Project>/<Episode>/` 下被手动生成或移动：

- `POST /waxa/projects/sync_dir` — 扫描分集目录，把匹配片段同步进分集时间轴。
- `POST /waxa/projects/reconcile` — 三向对账（目录 / 素材库 / 项目库）。
  - body：`{ project_id | id, episode_id, action: "reconcile" | "normalize", dry_run, import_matched, migrate_shots, copy_shared, archive_unmatched }`。
  - `action="reconcile"`（默认）：匹配导入、迁移分镜、归档未匹配项。
  - `action="normalize"`：按当前时间轴顺序规整活跃分镜文件名；参数 `dry_run`、`rename_archived`。

> 文件名规整不是独立端点，而是 `reconcile` 的 `normalize` 动作；旧版文档中的 `/waxa/projects/normalize` 路由已不存在。

## 10. 长镜头组与串行生成（22 帧尾视频续写规范）

当一组分镜超出单片时长上限（如高分辨率下 12–15 秒），相邻分镜用共享的 `long_take_group_id` 绑定为长镜头组（默认 `splice_overlap_frames=22`，对应 MiniMax H3 24fps 下约 `0.92s` 的原生音视频锚定窗口，可按镜头调整为 `0–120`）：

- `POST /waxa/projects/shots`，`action` 为 `link_long_take` / `unlink_long_take`，带 `project_id`、`episode_id`、`left_shot_id`、`right_shot_id`（可选 `overlap_frames`）。
- `POST /waxa/projects/shots`，`action` 为 `extract_long_take_tail`，带 `project_id`、`episode_id`、`shot_id`（可选 `overlap_frames`），自动用 FFmpeg 从前镜 `active` 视频截取末尾 **22 帧（视频 + 同步音轨）** 落盘至 `_long_take_refs/` 并登记入库，返回 `{ path, asset_id, url, overlap_frames, fps, duration_sec }`。
- **强制串行与 22 帧参考视频规则**：同一非空 `long_take_group_id` 内的分镜必须按 `timeline_order` **严格串行**生成，禁止并行，且**禁止仅截取前镜最后 1 帧图片做 I2V 硬接**（单帧会丢失运镜速率、物体惯性、光影风格与音轨节奏）：
  1. 正常生成组内第 1 片。
  2. 生成第 $k$ 片（$k \ge 2$）前，先调用 `extract_long_take_tail` 获取第 $k-1$ 片结尾 `splice_overlap_frames`（默认 **22 帧**）的**带音轨参考视频**（`path` / `asset_id`）。
  3. 将该尾片段作为 `ref_video_0`（或 MiniMax H3 原生 22 帧续写输入）喂给第 $k$ 片；动作速率、运镜轨迹、光影与音频氛围提示词必须无缝承接第 $k-1$ 片的结束状态。
  4. **自动裁除重叠头部**：Waxa Studio 已在**时间轴连播、一键导出成片 MP4（`stitch`）与 NLE FCP7 XML 导出**中自动对第 $k \ge 2$ 片裁掉前 `splice_overlap_frames` 帧，无需人工重复裁剪。

## 11. 灵感库与创作意图

- `GET /waxa/inspirations?limit=50` — 灵感列表。
- `POST /waxa/inspirations` — `{ prompt, attachments: [...], project_id?, intent? }`。
- `POST /waxa/inspirations/delete` — `{ id }`。
- `POST /waxa/inspirations/promote` — `{ id, project_id?, new_project_title? }`，把灵感提升为新项目或并入已有项目。
- `POST /waxa/create/interpret` — `{ prompt, attachments: [...], save: false, project_id?, intent? }`，解析创作意图；`save=true` 时同时落一条灵感记录。

## 12. 可选 stdio MCP 服务器

不经过 HTTP，直接以 JSON-RPC 2.0（协议 `2024-11-05`）经标准输入输出调用同一套项目数据：

```bash
python mcp_server.py --db <waxa_studio.db> [--output-dir <Output>]
```

`--db` 设置 `WAXA_STUDIO_DB`，`--output-dir` 设置 `WAXA_OUTPUT_DIR`。可用工具：

| 工具 | 用途 |
| --- | --- |
| `list_projects` | 列出全部项目及分集/分镜/资产计数 |
| `get_project_workspace_plan` | 项目级缺口总览：缺失文档槽位、空分镜、引用资产本地路径 |
| `get_episode_plan` | 单集生产计划：缺失分镜、坐标、提示词、参考资产路径、音频 cue |
| `upsert_document` | 新建/更新笔记、章节、剧本、大纲 |
| `create_document_slot` | 在文档内创建图/视频/音频占位槽位 |
| `fill_document_slot` | 登记本地生成文件并绑定到文档槽位 |
| `import_storyboard_script` | 从 Markdown / CSV / JSON 剧本批量创建占位分镜 |
| `fill_shot_from_file` | 登记本地文件并作为新版本挂到分镜坐标（幕/场景/片段，`clip_mode`: `update` / `insert`） |
| `attach_audio_cue` | 把本地音频挂到分集/幕/场景/分镜（BGM / 音效 / 台词） |
| `list_providers` | 列出已配置的生成后端（ComfyUI、本地导入、外部 API） |

## 13. 其他后端能力（参考索引）

- 视频处理：`POST /waxa/video/probe`、`/waxa/video/stitch`、`/waxa/video/project`；`GET /waxa/video/progress`。
- NLE 工程导出：`POST /waxa/projects/export`（`format`: `fcp7_xml` / `jianying` / `edl`、`fps`: `24|25|30|60`，可选 `act` / `scene`，导出含视频内嵌音轨与音频 cue）。
- 拼图：`POST /waxa/montage`。
- 素材整理：`GET/POST /waxa/organize/config`；`POST /waxa/organize/preview`、`/waxa/organize/run`、`/waxa/organize/file`。
- 发布：`GET/POST /waxa/publish/settings`、`GET/POST /waxa/settings/general`、`POST /waxa/publish/piclist/heartbeat`、`/waxa/publish/piclist/upload`、`GET /waxa/providers`。

## 14. 推荐 Agent 工作顺序

1. `GET /waxa/projects/list` 找目标项目；`GET /waxa/projects/plan?scope=workspace` 看全局缺口，或单集 `plan` 看本集缺口；跳过 `finalized=true` 的已定稿分镜，优先处理带 `agent_feedback` 的返修分镜。
2. 按能力 `GET /waxa/tools/resolve` 取所选工作流、默认 LoRA 与匹配角色配方；需要参考图/音视频时用 `asset_choices` / `audio_choices` 或素材检索定位。
3. 生成前把角色/场景/道具通过加载节点（或 HTTP 绑定）记录为 `asset_refs`；长镜头组先串行排好顺序。
4. 生成结果由保存节点入库，或经 MCP `fill_shot_from_file` / `fill_document_slot` 回写到对应分镜/槽位。
5. 手动落盘的文件用 `sync_dir` / `reconcile` 对账，必要时 `normalize` 规整文件名。
