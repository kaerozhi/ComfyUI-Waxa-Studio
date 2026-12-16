# Waxa Studio 架构与运维边界

本文描述 0.8.1 起的模块边界。入口文件仍负责页面/ComfyUI 路由注册，可复用
能力按职责拆成独立模块，避免数据库、文件事务和前端格式逻辑继续复制。

## 后端

| 模块 | 职责 |
|---|---|
| `studio_db.py` | 项目工作区业务入口：项目、分集、分镜、版本、剪辑与导出编排 |
| `waxa_studio_schema.py` | 项目库 schema、迁移与 revision trigger |
| `waxa_projects_query.py` | 项目列表/摘要/完整详情的只读查询与 signature |
| `assets_query.py` | ComfyUI 资产查询、HTTP 路由、索引协调与旧版兼容查询 |
| `waxa_assets_mv.py` | 资产物化投影、差异同步、后台节流与自动失效 |
| `waxa_asset_batch.py` | 评分/标签批量事务，以及服务端删除任务编排 |
| `waxa_ops.py` | 文件与数据库协调操作的 JSONL 审计日志 |
| `waxa_sqlite.py` | SQLite 文件 URI 转义与只读连接 |
| `waxa_security.py` | 局域网访问码、扫码票据、设备会话与 Host 校验 |
| `waxa_version.py` | Python 侧单一版本来源、页面版本注入与静态资源 cache query |
| `web/waxa/version.js` | 前端版本读取与资源 cache query |
| `standalone.py` | 独立 aiohttp 服务入口；复用同一组服务模块，不复制业务实现 |

### 项目只读链路

1. 页面轮询 `GET /waxa/projects/summary?id=...`。
2. 摘要只读项目元数据、精简分集与 counts，不解析媒体、版本或资产属性。
3. 任何项目子表写入由 trigger 递增 `project_revisions.revision`；摘要和完整
   详情返回同一个 `signature`。
4. 前端在 signature 不变时不请求完整项目；变化后才拉取并替换界面数据。
5. 本地编辑调用 `reloadProject()` 后，前端采用新 payload 的 signature，下一
   次轮询不会重复下载同一份完整项目。

### 资产查询链路

原始 SQL 始终是正确性基准。物化表位于插件自己的
`waxa_asset_flags.db`，不修改 ComfyUI 的资产库：

- `waxa_asset_mv` 保存路径、来源、媒体类型、评分、标题/描述、标签、版本和
  工作流标记，并为常用筛选/排序列建立索引；
- 一次同步在源库一致性读快照上扫描轻量行和标签，计算行指纹；
- 只有新增或指纹变化的行执行 UPSERT，消失的 ID 才执行 DELETE；未变化的行
  不解析 JSON、不重写索引；
- `waxa_meta.signature` 同时覆盖源库 marker 与 flags 版本。写入进行中或源库
  已再次变化时，旧 signature 不会匹配，页面回退原始 SQL，后台继续同步；
- 后台刷新默认做 2 秒节流，多次请求复用同一个待执行任务。

`WAXA_DISABLE_ASSET_MV=1` 强制走原始 SQL；`WAXA_MV_MIN_INTERVAL` 调整后台
节流秒数。`scripts/benchmark_assets_mv.py` 只创建临时合成库，用来复现十万
行规模的冷同步、空同步、单行变更和分页查询耗时。

## 前端

`web/waxa_assets_v026.js` 与 `web/waxa_project_v070.js` 仍是两个页面的编排
入口；可复用逻辑放在 `web/waxa/`，这样 ComfyUI 扩展加载器不会把子模块误
当成独立扩展入口：

| 模块 | 职责 |
|---|---|
| `theme_runtime.js` | 深色/浅色、系统跟随和主题色 |
| `asset_format.js` | 模型名、标签、数量/大小/时长格式化 |
| `project_utils.js` | 外链校验、幕编号、媒体缩略图辅助 |
| `assets_batch.js` | 资产批量选择与批量操作 UI |
| `live_sync.js` | 项目摘要轮询、WebSocket 触发与完整项目按需刷新 |
| `version.js` | 与 Python 一致的版本值与 cache query |

## 数据与文件事务

- 剪映导出先原子落盘到新目录，目标存在时生成新名称，绝不覆盖已有草稿。
- 重命名/校准/整理先写 `planned` 日志，再移动文件并更新数据库；任何一步
  失败都逆序恢复，并写 `rolled_back` 或 `failed`。
- 失败清理与日志写入是 best-effort，日志系统故障不会掩盖真正的数据错误。

## 启动与验收

- ComfyUI 入口：安装插件后由 ComfyUI 进程加载，资产库需开启
  `--enable-assets`。
- 独立入口：`standalone.py` 或 `start_waxa_studio.bat`，运行时依赖见
  `requirements-standalone.txt`；它复用路由器与数据库模块，所以与 ComfyUI
  入口的功能改动同步。
- `scripts/ci_checks.py` 检查 Python 编译、版本一致性和全部页面 JS 语法；
  `scripts/run_regression.py` 运行稳定离线测试集；GitHub Actions 调用同一
  组命令。
