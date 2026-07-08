# Agent API 设计：供 Claude Code / Hermes 使用的任务式接口

日期：2026-07-08
状态：待实现

## 背景与目标

Vidsight 目前有 Web 工作台和 CLI 两个入口。现在需要第三种形态：让 Claude Code、Hermes 等
LLM agent 能通过程序化接口调用 Vidsight，把视频/图文内容转换成 LLM wiki（本地 Markdown
知识库或 Notion 等外部系统）。wiki 的组织和写入由 agent 负责，Vidsight 只做取材管道：
解析链接、下载、ASR 转写、（可选）LLM 总结、入库、导出。

约束与需求（已与用户确认）：

- agent 可能与 Vidsight 跨机器部署，接口必须走 HTTP。
- 两种总结模式都要支持：agent 直接读转写原文自己提炼；或使用 Vidsight 的 LLM 总结结果。
- 典型场景：单链接即时处理、批量处理（一次提交多个链接）。
- 不需要：库检索类新接口（现有接口已够）、订阅/定时拉取。

## 方案选型

选定方案：**Agent 友好的 HTTP API + Claude Code skill**。

- 现有 `/api/analyze` 走 SSE 长连接，agent 用 curl 消费不便且易超时；补一个任务式
  （submit → poll → fetch）入口即可，核心管道 `AnalysisService` 全部复用。
- 备选的 MCP server 方案被推迟：转写原文动辄数万 token，MCP tool result 直接进 agent
  上下文，需要额外设计分页/资源链接；且长任务在 MCP 中同样要拆成 submit/poll。
  未来若需要，可在本次的 job API 之上包一层 MCP，不冲突。
- CLI JSON 方案出局：跨机器不可用，且 CLI 目前只有抽取式摘要，补齐等于重写 web 管道。

## 架构

新增模块 `web/agent.py`：内存 job 管理器 + 3 个 REST 端点，挂在现有 FastAPI app 上。
job runner 作为 asyncio 任务在后台消费 `AnalysisService.analyze_url()` 的事件流，把进度
写入 job 状态。核心分析管道零改动。

```
agent (curl/httpx)
  │  POST /api/agent/analyze          → {job_id}          (202)
  │  GET  /api/agent/jobs/{job_id}    → {status, message, record_id?}
  │  GET  /api/analyses/{record_id}   → 结构化 JSON（现有接口）
  │  GET  /api/analyses/{id}/export/markdown | /export/text（现有接口）
  ▼
web/agent.py (JobManager) ──消费事件流──► web/analysis.py (AnalysisService，不改)
```

## API 设计

### POST /api/agent/analyze

- 请求体：复用现有 `AnalyzeRequest` schema（`url`、`use_llm`、`api_key`、`asr_model`、
  `allow_archive`、`sync_on_complete` 等字段全部可用）。
- 响应：`202 {"job_id": "<uuid>"}`。
- 提交即入队，不做同 URL 去重（重复提交产生重复分析，由 agent 自行避免）。

### GET /api/agent/jobs/{job_id}

响应字段：

| 字段 | 说明 |
| --- | --- |
| `status` | `queued` / `running` / `done` / `error` |
| `message` | 最近一条进度消息（来自事件流的 `msg`，如「未找到字幕，启动本地 ASR 转写...」） |
| `record_id` | `done` 时给出，用于取结果 |
| `error` | `error` 时给出，中文错误信息（来自 `VideoSummaryError` 等） |

- job 不存在（含服务重启丢失）→ `404`，agent 应重新提交。

### 取结果（全部复用现有接口）

- `GET /api/analyses/{id}`：结构化 JSON（含 overview、亮点、章节、关键词、转写行）。
- `GET /api/analyses/{id}/export/markdown`：总结 + 原文 Markdown。
- `GET /api/analyses/{id}/export/text`：纯转写文本。

### 两种总结模式

- **agent 自己提炼**：提交时 `use_llm: false`，不需要任何 LLM key；产出转写 + 元数据
  入库，agent 拉 `/export/text` 或 `/export/markdown` 自行提炼。
- **用 Vidsight 总结**：`use_llm: true`；key 用请求体携带的，或服务端 `DEEPSEEK_API_KEY`
  环境变量兜底（现有 `resolve_api_key` 机制，不改）。

## Job 管理

- job 状态存内存 dict；服务重启即丢，不做持久化（YAGNI；agent 收到 404 重提即可）。
- 终态（`done`/`error`）job 保留 1 小时后清理，清理在状态查询/提交时惰性触发。
- 并发限制：ASR 吃 CPU，用 `asyncio.Semaphore` 控制同时运行的 job 数；默认 2，
  环境变量 `VIDSIGHT_AGENT_MAX_JOBS` 可调。超出的 job 处于 `queued` 状态排队。
  批量场景 = agent 一次提交 N 个 job，服务端自动排队。

## 鉴权

- 环境变量 `VIDSIGHT_AGENT_TOKEN`：设置后 `/api/agent/*` 端点要求
  `Authorization: Bearer <token>`，不匹配返回 `401`；未设置则不校验（本机零配置）。
- 只保护 agent 端点。整体暴露边界仍按 README 建议走 VPN/反向代理，本次不动全站鉴权。

## Agent 说明书

- `docs/agent-api.md`：权威 API 文档，内容包括——端点与字段、提交→轮询（建议间隔
  5-10 秒）→取结果流程、批量并发提交姿势、两种总结模式的选择、长转写防上下文爆炸的
  用法（先 `GET /api/analyses/{id}` 看 overview/章节，再决定是否拉全文）、鉴权配置。
  Hermes 等其他 agent 直接使用这份文档。
- `skills/vidsight/SKILL.md`：Claude Code skill 精简版，指向 `docs/agent-api.md`，
  约定 `VIDSIGHT_BASE_URL`、`VIDSIGHT_AGENT_TOKEN` 环境变量。用户复制或软链到
  `.claude/skills/`（或项目 `.claude/skills/`）即可启用。

## 错误处理

- 分析失败：job 置 `status: error`，`error` 字段为中文错误信息。
- 未知 job：`404`。
- 鉴权失败：`401`。
- 请求体校验失败：FastAPI 默认 `422`。

## 测试

新增 `tests/test_agent_api.py`，模式参考现有 `tests/test_api.py`（httpx + monkeypatch）：

- monkeypatch `AnalysisService` 为假事件流，测：提交返回 job_id → 轮询到 `done` 拿
  record_id；事件流报错 → `error` 状态与错误信息。
- token 设置时的 401 / 正确 token 通过；未设置 token 时不校验。
- 并发上限：提交超过上限的 job，多余的处于 `queued`。
- 未知 job_id → 404。

## 范围外（明确不做）

- MCP server（未来可在 job API 上加层）。
- job 持久化、跨重启恢复。
- 全站鉴权、用户体系。
- 订阅/定时拉取、库检索类新接口。
