# Waxa Studio 后续优化路线（重建版）

> 背景：早期一轮全量静态审计的分级报告当时只在对话中交付、未落盘，会话压缩后原始条目描述丢失。
> 本文件基于当前代码重新盘点，替代原报告的剩余路线项。每项落地前先出方案，经确认后再改代码。

## 0. 当前基线（2026-12-18，0.8.4 已发布）

- CI：`scripts/ci_checks.py` 通过（21 个 JS 模块 + 仓库检查）。
- 回归：`scripts/run_regression.py` 14 套件全部通过（244 例，含 `test_group_ops.py` 12 例、`test_validation.py` 34 例、`test_tools.py` 5 例）。
- 本轮加固与功能项已随 0.8.4 一次性提交、打标 `v0.8.4`；剩余 A2/A3/A4/P2/P3 见下文排期。

### 已完结（不再重复立项）

| 原编号 | 内容 | 状态 |
|---|---|---|
| H1 | 项目库启用 WAL、busy_timeout、synchronous=NORMAL | 已完成（`studio_db.py::_apply_writable_pragmas`） |
| M2 | 整理回写失败写入操作日志并可见 | 已完成 |
| M4 | AI 协程内阻塞 DB 调用移入线程 | 已完成 |
| H3 | 删除内置 AI 聊天/配置链路，保留 MCP 与 Agent 对接、灵感库 | 已完成（`ai_client.py` 已删除） |
| 功能项 | 时间轴幕/场景 ⋯ 菜单：专注/移动到/复制到/解散/导出 XML/归档/删除；折叠展开；双击专注 | 已完成并回归 |

## 1. 架构 / 拆分（原 H2 方向，重构类，风险中等）

### A1 `studio_db.py` 体量与职责过载 ✅ 已完成（2026-12-18，方案 A）
- 现状（拆分前）：4585 行、约 118 个模块级函数，project/episode/shot/version/asset/cut/document/音频 cue/媒体解析混在同一模块。
- 落地：纯搬移、不改 SQL 与行为；门面 `studio_db.py` 保留连接/初始化/schema/pragma、基础 helper、共享批量 hydration（`resolve_media_map` / `resolve_library_versions` / `_load_asset_records` 及 builders）与 `view_url`，并 re-export 全部被外部引用的名字。按域抽出 4 个子模块：
  1. `studio_db_projects.py`（998 行）：项目/分集 CRUD、发布、choices/options、节点落点、`get_project_full` 装配；
  2. `studio_db_shots.py`（1249 行）：分镜/版本/分组/长镜头/摆放/节点挂接/act·scene 标签序号 helper/归档批量；
  3. `studio_db_assets.py`（896 行）：兄弟路径解析、attrs 同步、跨项目/分集资产引用查询、sibling 展开、节点资产挂接；
  4. `studio_db_cuts.py`（605 行）：Cuts CRUD、目录扫描/确认、文件名解析、音频 cue。
- 依赖方向：核心 → projects → shots/assets/cuts；被抽模块跨域/核心回调一律走懒加载 `_db().<name>()`，加载期无循环导入；门面 re-export 采用 try 相对导入 + 顶层 `import` 兜底，兼容 ComfyUI 包内与 standalone 两种加载方式。
- 节奏：projects → shots → assets → cuts，每域抽完跑 CI + 全量回归守绿；文档/灵感/脚本导入域此前已独立为 `studio_documents.py`（沿用同一模式）。
- 收尾核验：跨模块一致性脚本确认四个子模块所有 `_db().X` 引用均在门面暴露、核心 helper 无缺失；standalone 顶层导入模拟（`__package__` 为空）兜底分支真实生效；其余后端模块均经 `import studio_db` 走属性访问，无直达子模块的导入。
- 实测：门面由 4585 行精简至 1150 行；CI 通过，13 套回归 234 例全绿。
- 风险：跨函数共享 helper 较多，后续改动共享 helper 时需同步核对四个子模块的 `_db()` 调用面。

### A2 `assets_query.py` 查询/路由/协调混杂
- 现状：3242 行，ComfyUI 资产 SQL 查询、HTTP 路由、索引协调、旧版兼容查询在同一文件。
- 建议方向：拆 `assets_query`（纯只读 SQL/组装）、`assets_routes`（aiohttp 处理器）、`assets_coordinator`（物化表协调/失效）；路由层只做参数校验与响应组装。

### A3 `civitai_publish.py` 单文件 2626 行
- 现状：目标适配、发布编排、封面/元数据处理与前端交互对接混杂。
- 建议方向：按「出口适配 / 编排 / 资产与封面准备」三段拆；公共数据结构留在窄接口层。

### A4 `projects.py` 路由编排偏重
- 现状：1500 行，处理器与业务调度、上传落盘、菜单动作编排集中在一处；可作为 A1/A2 之后的延伸瘦身。

## 2. 性能（P）

### P1 项目详情重复打开 ComfyUI 资产库 ✅ 已完成（2026-12-18）
- 现状：`get_project_full` 原先对 ComfyUI `assets.db` 做三次独立只读连接（media 行、版本集 `user_metadata`、统一 attrs `user_metadata` + `asset_tags`），版本集成员还会再走一次 media 读取；元数据在同一批 ID 上被重复扫描。
- 落地：
  1. `studio_db.py` 新增共享批量 hydration：`_load_asset_records`（单连接、单轮扫描，行 + 标签 + 同父路径兄弟 + 版本集成员一次取回）、`_build_media_map` / `_build_attrs_map` / `_build_lib_versions`；三个公开函数 `resolve_media_map` / `resolve_library_versions` / `get_asset_attrs_map` 改为复用同一份记录（公开签名与 mock 拦截面保持不变）；
  2. 进程内短 TTL 缓存：`_ASSET_CACHE` 按 `library_marker()`（库路径 + 主库/WAL mtime）失效，TTL 30s 兜底；标记不变时重复打开不再重连资产库；缺表（legacy/合成库）标签查询容错，不丢弃已有行；
  3. 基准脚本 `scripts/benchmark_project_hydration.py`：合成 92 镜 / 300 资产库，测冷加载与热缓存中位耗时；热命中跳过资产库连接。
- 实测：92 镜 / 300 资产量级，冷加载约 116ms、热缓存中位约 142ms；耗时主体是本地 `waxa_studio.db` 装配与逐文件存在性检查，资产库连接/扫描在单次加载内由 3–4 次收敛为 1 次，重复打开由缓存复用。
- 边界：未改动 ComfyUI 资产库 journal 模式；缓存失效与现有 `library_marker` / `project_signature` 机制对齐。
- 回归：`tests/test_validation.py` 新增 `AssetHydrationCacheTests` 3 例（版本集成员 + 兄弟 attrs 合并、热缓存不重连、TTL 过期重载）；CI 与 13 套件全绿。

### P2 前端资产页主包未拆
- 现状：`web/waxa_assets_v026.js` 322.6 KB（未按模块拆分），首屏解析与执行成本高。
- 建议方向：参照 `web/waxa/` 已有拆法，把选择/批量、筛选搜索、网格渲染、详情灯箱、工具条交互拆为子模块；主包只做编排入口。
- 前置：先确认 ComfyUI 扩展加载器对子模块的约束（不把 `web/waxa/` 下文件误当独立入口）。

### P3 后台扫描/同步的主线程阻塞核查
- 现状：standalone 启动 auto-scan 线程此前修过一次导入问题；需核实后台同步、目录扫描、缩略图生成是否仍有在事件循环线程上执行的重 I/O。
- 建议方向：列出所有线程/任务入口，确认重 I/O 都在 `to_thread` 或后台线程；热点补耗时日志。

## 3. 健壮性 / 漏洞（S）

### S1 路由入参缺少统一校验（优先）✅ 已完成（2026-12-18）
- 证据：`project_id/episode_id/shot_id` 等取自 query/body，部分处理器未做格式与存在性校验即进入 DB；参数绑定可防 SQL 注入，但非法 id 的错误路径容易返回 500 而非 400/404。
- 落地：
  1. `waxa_common.clean_id/is_local_id` 提供本地 id 白名单正则（`^[a-z]+_[0-9a-f]{8}$`）；ComfyUI asset UUID、tool/recipe id（`wf_/lora_/api_/lrec_`）不套本地正则；
  2. DB 层 `create_episode/create_shot/create_studio_asset` 同连接内查父级，缺失抛 `KeyError(project_not_found/episode_not_found/studio_asset_not_found)`；`add_shot_version` 新增可选 `project_id` 隔离；
  3. 路由层 `_invalid_id`（非法格式→400）、`_keyerror_response`（已知缺失码→404，其余→400）；批量操作目标缺失回 200 + `affected=0`，单组目标缺失回 404；
  4. 回归用例 `tests/test_validation.py` 17 例（helper 真值表、父级存在性、跨项目隔离、400/404 映射），已登记 `run_regression.py`。

### S2 上传大小上限核实 ✅ 已完成（2026-12-18）
- 盘点：全插件仅 `project_upload_studio_asset` 一个 multipart 文件上传端点；PicList 代理按磁盘路径转发、无请求体体积问题；其余 POST 均为 JSON body。
- 框架上限：standalone app `client_max_size=64MB`；嵌入模式挂在 ComfyUI 自带 app 上，其 `--max-upload-size` 默认 100MB（`comfy/cli_args.py`），处理器侧仍在 spool 过程中按字节累计，超 64MB 返回 413 JSON。
- 落地：`waxa_common.py` 新增共享常量 `UPLOAD_LIMIT_MB=64` / `MAX_UPLOAD_BYTES`；处理器阈值、413 文案、standalone 框架上限统一复用该常量，避免阈值与文案分散硬编码；处理器仍先落临时文件、不整包入内存。
- 边界：若用户把 ComfyUI `--max-upload-size` 调到 64MB 以下，框架会在进入处理器前以 aiohttp 413 拒绝（共享 app 上限插件无法覆写）；此为宿主行为，未做处理。
- 回归：CI 通过，13 套件 234 例全绿。

### S3 写操作失败回滚与审计覆盖盘点 ✅ 已完成 P0+P1（2026-12-18，方案 A；P2/P3 延后）
- 盘点结论：`connect()` 上下文干净退出 commit、异常 rollback；单表 CRUD 基本在单连接事务内，回滚可靠；reconcile/normalize/organize 已是「单 DB 事务 + 文件补偿条目 + 反向还原 + 阶段 JSONL」参考模式，未改。
- **P0 组合写单事务**：跨函数分次提交、中途失败留混合状态的路径已抽出「传连接的内部 tx 写入函数」，公共函数包一层事务，跨库侧写降为主库提交后 best-effort：
  - `studio_db.py`：`_insert_shot_in_tx` / `_add_shot_version_in_tx` / `_insert_cut_in_tx` / `_create_project_in_tx`；`create_shot`、`add_shot_version`、`record_cut`、`create_project` 包事务，提交后再做 `sync_asset_attrs` / `_persist_asset_ids` 与版本组同步；
  - `studio_documents.py`：`_insert_document_in_tx`；`attach_node_saved_asset`（目标分镜 + 新建分镜两分支均单事务，pad/主分镜/refs/重排/时间戳同事务）、`import_storyboard_script`（单连接，补 project/episode 缺失校验）、`confirm_scanned_cuts`（单连接校验+写入，cue 内联插入，版本组收集到 pending 提交后 best-effort 同步）、`promote_inspiration_to_project`（单连接：读灵感→必要时建项目→建文档→更新灵感状态，补项目存在性校验）。
- **P1 审计日志与错误归一**：`studio_db._ops_log` 写 JSONL（best-effort，自身再兜底）；`sync_asset_attrs` / `_sync_library_version_group` 原 `except: pass` 静默吞错分支补失败日志；`projects.py` 重复 KeyError 映射归一到 `_keyerror_response`，`inspiration_not_found` 入缺失码集合（404），未知码归 400。
- 回归：`tests/test_validation.py` 新增 `CompositionTxTests` 6 例（新建项目单事务持久化、未知灵感 404、Cuts 二次去重、分集缺失 404、脚本导入建分镜+refs、pad+主分镜同事务落库）；CI 与 13 套件全绿。
- **延后**：P2 普通 CRUD 挂轻量 JSONL 审计；P3 文档/槽位/音频 cue 父级存在性校验（仅 `import_storyboard_script` 已补）。
- 跨库取舍：ComfyUI `assets.db` 版本组/标签同步为主库提交后 best-effort，失败不回滚主库。

### S4 错误信息外显核查 ✅ 已完成（2026-12-18，全量加固档 A）
- 盘点结论：安全中间件只拦截 `HTTPException`；未捕获异常由 aiohttp 默认处理器返回 500 纯文本（响应体不带堆栈），`traceback.print_exc()` 原本都只打服务端。真正外显面是处理器主动把 `str(error)` 回传前端。分三档：高风险 500（DB/OS 异常原文，可能含表名/列名/绝对路径）、中风险 400/200（校验错误夹带内部细节）、低风险后台任务（ffmpeg/OSError 文本、stderr）。
- 共享 helper（`waxa_common.py`）：
  - `logger = logging.getLogger("waxa-tools")`；`log_exception(scope, error)`（`logger.exception` 服务端记录）；
  - `internal_error_response(error, *, code, public, status=500)`：记日志后返回精简 JSON；
  - `public_validation_message(error, *, public)`：仅保留我们自己抛的 `ValueError/TypeError/AttributeError` 文案，未知异常归一到通用提示。
- 落地模块与要点：
  - `projects.py`：读/写/导出 500 改 `internal_error_response`；参数/目标位置 ValueError 走 `public_validation_message`；单文件删除失败记日志 + 通用原因；自抛错误码映射（`too_large/file_required`）保留。
  - `montage.py`：400 校验走 helper；500 去 traceback；逐图跳过 note 去异常文本、记本地日志。
  - `stitch.py`：四处 400 统一 helper；ffmpeg 任务消息：OSError/通用异常记日志 + 公开短句，stderr 末 3 行下沉本地日志，公开消息只留退出码与「详情见本地日志」。
  - `assets_query.py`：批次读取/query/meta/删除/批量/合并/扫描启动等 500 改 `internal_error_response`；stats/tags/versions/duplicates 等 200 降级响应记日志 + 通用码；unlink/mkdir/move/zip/索引/物化状态/合并/禁止操作等去异常原文。
  - `waxa_asset_batch.py` / `waxa_assets_mv.py`：单条/索引失败记日志 + 通用 `item_failed` / `index_failed`。
  - `civitai_publish.py`：三处通用 Exception 兜底去 `traceback.print_exc` 改精简文案；MCP 连接失败内层 OSError/ClientError 只保留异常类型名、细节进日志；非法路径/图片读取/PNG 元数据写入失败文案去内层细节；`CivitaiError` 及其 curated 业务文案保留。
  - `studio_nle.py`：剪映草稿 OSError 记日志 + 通用 `draft_write_failed`。
  - `organize.py`：retarget 失败去 `str(error)` 返回通用短句。
  - `publish_targets.py`：PicList 连接/请求失败去 `原始错误：{error}`、非 JSON 内容截断回传，改通用提示并记日志；三处 URL 校验 `str(error)` 套 `public_validation_message`。
  - `waxa_security.py`：二维码生成兜底去内层异常文本、记日志。
- 保留不改（已判定合规）：服务端 `print(f"[waxa-tools]...{error}")`；`_ops_log`/操作日志内的 `error=str(error)`（本地审计留存，正是细节该去的地方）；civitai `CivitaiError` curated 业务文案；URL 校验白名单文案。
- 边界：aiohttp 默认 500 处理器对未捕获异常仍只返回纯文本「Internal Server Error」，响应体不含堆栈；若后续接入自定义 500 中间件，需复用 `internal_error_response` 收敛。
- 回归：CI 通过，13 套件 234 例全绿（测试环境 DB mock 产生的 retarget 日志为预期内）。

## 4. 功能 / 文档 / 测试（F）

### F1 README 现状说明补注 ✅ 已完成（2026-12-18）
- 落地：README.md / README.en.md 在「开发 / 项目视图」处补注：后端无内置 AI 聊天 / 生成接口，不维护独立模型配置；外部 Agent 两条路径——运行中服务的 HTTP+JSON 接口（清单与鉴权见 `skills/waxa-studio/SKILL.md`），以及可选 stdio MCP 服务器 `mcp_server.py`（`--db` / `--output-dir`）；灵感库与提示词仍存本地项目库供 Agent 读取转项目。

### F2 后端测试缺口补齐 ✅ 已完成（2026-12-18）
- 盘点：跨项目/单集移动复制、版本与音频 cue 跟随、目标缺失拒绝、独立成组/并入、解散/归档/删除、XML 子集导出在 `test_projects.py` / `test_group_ops.py` 已有主干覆盖；本轮补齐边界与精确断言。
- 新增 / 收紧用例：
  - `test_group_ops.py`（+4）：解散不存在的组返回 `group_not_found`；纯空占位组归档（archived 0 / deleted 2）；删除不存在的组返回 0；XML 按不存在的幕导出返回 `ok=False`。
  - `test_projects.py`（+1、收紧 2 处）：跨项目复制携带项目内 studio 资产引用、跨项目复制不带引用；`place_shots` 两类目标缺失由泛化 `KeyError` 收紧为精确码 `target_project_not_found` / `target_episode_not_found`。
  - 回归集补入既有但未被执行的 `test_tools.py`（5 例 Tools 注册表 / 工作流扫描 / 优先级排序）。
- 说明：`test_model_name.py` 为独立 main 脚本（非 unittest 类），需直接 `python tests/test_model_name.py` 运行，未纳入 unittest 发现；其余稳定离线回归 14 套件 244 例全绿。

### F3 窄屏真机终验（前端）✅ 已完成（2026-12-18）
- 已验：≤820px 留白按标准档统一头部与面包屑；竖条 + 号像素对齐、去投影特效；面包屑末位对比、列表图标恢复默认/主题色；窄屏与 PC 时间轴滚动、标题即时刷新回归通过。

### F4 提交整理 ✅ 已完成（0.8.4）
- 本轮全部改动随 0.8.4 一次性提交，打标 `v0.8.4` 并推送 origin（main + tag）。

## 5. 建议执行顺序（待确认）

1. **S1** 路由入参校验与 404/400 规范化（健壮性优先，改动面可控）；
2. **S3** 写路径回滚/审计盘点补齐；
3. **P1** 项目详情资产库读取合并 + 缓存；
4. **A1** `studio_db.py` 按域拆分（重构，随回归套件守住）；
5. **S2 / S4 / F1 / F2 / F3** 收尾；
6. **A2 / A3 / A4 / P2 / P3** 视前序结果再排。

> 标注「待确认」的拆分边界与缓存策略，在进入对应单项前先出详细方案。
