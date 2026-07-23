# Vidsight 全项目 Review 更新（2026-07-20）

## 说明

本次是对 [`project-review-2026-07-15.md`](project-review-2026-07-15.md)（28 条发现，P0-P3）的复核，而不是从零重新审查。5 天内落地了 PR #80-#84（4 项缺陷修复、中优先级清理、归档/重解析修复、可持久化可取消任务 + OCR 阅读视图 + code-review 修复、云端 ASR），因此本次逐条核对原有 28 条发现在当前 `main`（commit `0bf6de3`）上的真实状态，并新增审查了 PR #83、PR #84 引入的新代码，以及文档准确性。三路只读审查（不改代码）并行执行后人工去重合并。

## 结论摘要

- **28 条原始发现中，只有 1 条完全修复**（#4 脚本执行位）；5 条部分修复（#12、#13 确认与 #82 修复的是两个不同 bug、#16、#17、#18）；**其余 22 条完全未处理**。
- **本次会话新增的云端 ASR（PR #84）复刻了 #1 同款的服务端密钥外带漏洞**：`resolve_asr_api_key()` 在客户端 `asr_api_key` 为空时无条件回退到 `ASR_API_KEY` 环境变量，而 `asr_api_base` 完全由客户端控制、没有 host/scheme allowlist。**由于上一轮对话刚把一个真实的 Groq key 写进了 `.env` 的 `ASR_API_KEY`，这个 key 现在和 `DEEPSEEK_API_KEY` 一样处于可被任意客户端通过自定义 `asr_api_base` 外带的风险中。**
- 其余新代码（durable jobs、OCR 阅读视图）质量总体可以，各有一条中等严重度问题：任务持久化在进程崩溃的极窄窗口内可能误报“中断”；小红书 OCR 对图片数量/大小无上限且失败被静默吞掉。
- 文档基本跟上了代码变化（README 的 ASR_API_KEY 说明是准确的），但 `docs/agent-api.md` 遗漏了本地上传端点的完整说明和新增的云端 ASR 字段。

## P0 — 立即处理

### 1.（2026-07-23 已修复）服务端环境 API Key 可被客户端指定的 `api_base` 外带

状态：**RESOLVED**。`web/schemas.py` 的 `resolve_api_key()`/`resolve_asr_api_key()` 现在都接收 `api_base` 参数，只有当请求使用的是服务端默认的 `DEFAULT_API_BASE`/`DEFAULT_ASR_API_BASE` 时才会回退到 env key；客户端自定义了 `api_base`/`asr_api_base` 但没带自己的 key 时，直接返回空字符串（后续走"未配置 Key"的正常报错路径，不会把 env key 转发出去）。回归测试见 `tests/test_schemas.py`。

2026-07-23 补充修复：`web/app.py` 新增 `RejectCrossOriginWritesMiddleware`，对所有 POST/PUT/PATCH/DELETE 请求校验 `Origin`（或 `Referer`）与本机 `Host` 是否一致，不一致则 403。这堵住了 `/api/analyze_local`（无认证、`multipart/form-data`，浏览器发起跨站表单提交无需 CORS 预检）的 CSRF 触发路径本身，而不只是 key 外带这一个后果。回归测试见 `tests/test_api.py` 的 `test_cross_origin_write_is_rejected` 等三个用例。局限：只挡 Origin/Referer 存在且不匹配的情况，不能替代真正的 CSRF token；且依赖浏览器诚实上报这两个头（长期看仍应考虑同源加 `SameSite=Strict` 的 session/token 机制，而不是仅靠头部校验）。

仍未处理：撤销/轮换已写入 `.env` 且在对话记录中暴露过的真实 `ASR_API_KEY`（这是本仓库无法通过改代码解决的一项，需要去对应服务商后台操作）。

### 1b.（2026-07-23 随 #1 一并修复）云端 ASR 复刻了同一漏洞模式

状态：**之前新发现的 P0，现已随 #1 同一次修复解决**。

影响：`web/schemas.py` 的 `resolve_asr_api_key()`（本次会话 PR #84 新增）：

```python
def resolve_asr_api_key(client_key: str) -> str:
    return client_key.strip() or os.getenv("ASR_API_KEY", "")
```

与 `asr_api_base` 完全由客户端提供（`AnalyzeRequest.asr_api_base`，经 `web/app.py`、`web/agent.py` 的 Form 参数、JSON body 均可设置）组合后，攻击者只要能访问到该服务端口：把 `asr_api_key` 留空、把 `asr_api_base` 指向自己控制的地址，服务端就会把 `ASR_API_KEY` 塞进发往该地址的 `Authorization: Bearer ...` 请求头（`core/asr.py` `transcribe_with_cloud_asr()`）。`core/asr.py` 的 `normalize_asr_api_base()` 只做路径规整，不做 host 校验。

证据：`web/schemas.py`（`resolve_asr_api_key`）、`core/asr.py`（`transcribe_with_cloud_asr`、`normalize_asr_api_base`）、`web/app.py`/`web/agent.py`（`asr_api_base`/`asr_api_key` Form 字段）。

建议：和 #1 用同一个修复——env key 只能配合服务端固定/allowlist 的 base 使用；客户端自定义 `asr_api_base` 时必须同时提供客户端自己的 `asr_api_key`，否则拒绝请求或忽略 env 回退。**这是本次审查里唯一建议立即处理的一条**，因为 `.env` 里现在有一个真实的、已经在对话记录里暴露过的 key 处于该风险下。

## P1 — 核心功能与数据风险（原 #2、#3、#5、#7 复核）

- **#2（本地上传 `job_id` 契约错误）— STILL OPEN**。`submitLocalAnalysis()`（frontend/src/lib/api.js）仍用 `checkedFetch`（返回原始 `Response`），`ProcessingPanel.vue` 仍按已解析 JSON 读取 `submitted.job_id`；组件测试仍 mock 成正确形状掩盖了这个 bug。真实浏览器本地上传流程里 `job_id` 是 `undefined`。
- **#3（Agent token 会打断 Web 自身流程）— STILL OPEN**。前端仍未发送 `Authorization` header；`web/agent.py` 的 `verify_agent_token` 仍对 `/api/agent/*` 全量校验。设置了 `VIDSIGHT_AGENT_TOKEN` 会让网页端解析/上传/轮询/取消全部 401。
- **#4（脚本执行位）— RESOLVED**（PR #83 修复，已复核确认 `serve`/`vidsight`/等均为 `100755`）。
- **#5（记录主键无平台命名空间）— STILL OPEN**。`web/analysis.py` 仍直接用 `info.external_id` 作为 `entry_id`；B 站 `?p=1`/`?p=2` 仍共享同一 bvid 主键，互相覆盖。
- **#7（本地上传记录无法重新解析）— STILL OPEN**。PR #82 新增的 `reanalyze`/`retranscribe` 端点对普通 URL 记录有效，但本地上传记录的 `source_url` 仍是文件名而非可用 URL，原文件仍在任务结束后被删除；`WorkbenchPanel.vue` 仍对所有记录（含 `platform=local`）显示这两个按钮。

## P2 — 安全、可靠性、架构与体验（原 #8-22 复核 + 新发现）

按严重度排序，只列仍未解决 / 部分解决的：

1. **#8 SSRF（STILL OPEN）** — `platforms/extractors/ytdlp.py`、`web/app.py` 播放列表接口、`core/archive.py` 均无 IP/host/重定向校验，可探测内网或云元数据地址。
2. **#9 请求模型无边界（STILL OPEN）** — `web/schemas.py` 的 `max_tokens`/`chunk_chars`/`work_dir`/列表 `limit/offset` 等仍无 `Field(ge/le)` 或 allowlist 校验。
3. **#11 取消无法真正终止线程池任务（STILL OPEN，缓解方式不同）** — PR #83 加了 5 秒宽限期延迟删除临时文件（`_delayed_unlink`），缓解了文件竞态，但 `future.cancel()` 依然不能打断正在运行的 ASR/LLM 线程本身，取消后模型调用仍会跑完。
4. **#18 归档图片无大小/MIME 限制（部分修复）** — PR #82 顺带给输出扩展名加了白名单（`.jpg/.png/...`），但下载仍是 `resp.read()` 一次性读入内存、无大小上限、不校验实际 `Content-Type`。
5. **#16 LLM JSON 无 schema 校验（部分修复）** — `web/app.py` 现在会检查 `summary["overview"]` 是非空字符串，但 `RewriteCommitRequest.summary` 仍是无约束 `dict`，`chapter_outline`/`keywords` 等字段类型仍未校验。
6. **#17 `.env` 加载覆盖显式环境变量（部分修复）** — PR #80 加固了 parser（引号、注释、`export`），但依然在 import 时无条件 `os.environ[k] = v`，仍依赖启动目录下是否存在 `.env`。**这个问题现在更值得关注**：如果生产环境是通过 systemd/Docker 显式设置 `ASR_API_KEY`/`DEEPSEEK_API_KEY`，一个遗留在启动目录的旧 `.env` 会静默覆盖它们。
7. **#10 上传大小与前端超时不匹配（STILL OPEN）** — 2GB 上限 vs `submitLocalAnalysis` 仍继承 30 秒默认超时。
8. **#12 SSE/Agent 双套 API（部分修复）** — 前端组件已全部改用 Agent job API（drift 类 bug 的活跃触发路径已关闭），但 `web/app.py` 的旧 SSE 路由和 `frontend/src/lib/api.js` 里未使用的 wrapper 仍留着，是潜在的维护陷阱。
9. **#13 Provider 切换误判未保存更改（STILL OPEN，确认与 #82 修的不是同一个 bug）** — `SettingsPanel.vue` 的 `onSwitchProvider()` 切换 provider 时仍未调用 `suppressDirty`，deep watch 仍会误标脏。
10. **#14/#15 长内容静默截断（均 STILL OPEN）** — 单记录问答仍只读前 `max_input_chars`；超长总结仍静默丢弃 60 个 chunk 之后的内容，UI 均无提示。
11. **#19 `window.open` 缺少 `noopener,noreferrer`（STILL OPEN）**。
12. **#20 可访问性缺口（STILL OPEN）** — click-only div、缺少 dialog 语义、iframe 缺 `title` 等均未处理。
13. **#21 Router/screen 双轨、面板常驻挂载（STILL OPEN）** — 离开 Processing 屏幕后其恢复/轮询逻辑仍在后台运行。
14. **#22 文件体积**（跟踪） — 多数文件持平；`SettingsPanel.vue` 因本次云端 ASR 设置项从 769 行增至 834 行（+8.5%），趋势变差但未达 15% 阈值。

## 新发现（PR #83 / #84 引入的代码，此前未被审查过）

### N1. Job 持久化在进程崩溃的窄窗口内可能误报“中断”（P2）

影响：`JobManager._persist()`（web/agent.py）对包括终态 `done`/`error` 在内的每次写入都是 fire-and-forget（`run_in_threadpool` 派发后立即返回，不 await）。如果进程恰好在内存状态已置为 `done` 但该后台持久化任务尚未真正执行完 `save_job` 时被杀掉，重启后 `mark_incomplete_jobs_interrupted`（web/library.py）会把这个实际已经跑完的任务标记成“服务重启导致任务中断”。底层的分析结果记录本身不会丢（`_persist_elapsed` 是被 await 的），只是任务状态展示会误报。

建议：终态写入（done/error）应该 await 完成后再返回，或在启动时用底层分析记录是否存在来交叉校验/修正误报的 “interrupted” 状态。

### N2. 小红书 OCR 对图片数量/大小无上限，失败被静默吞掉（P2）

影响：`platforms/extractors/xiaohongshu.py` 用裸 `except Exception: ocr_text = ""` 吞掉所有 OCR 失败（rapidocr 未装、网络失败、图片损坏都不会有日志或用户提示）；`core/net.py` 的 `download_image()` 对每张图仍是无大小上限的 `response.read()`，且循环下载 `imageList` 里的图片数量也没有上限——笔记图片多或体积大时会造成同步阻塞和内存压力，是与 #18 同类的第二处未加限的下载点。

建议：给 OCR 失败加日志（至少 `logger.warning`），给单图大小和单笔记图片数量加上限，参考 #18 的整改一并处理。

### N3. 云端 ASR 上传无大小上限（P3，衍生自 #1b）

影响：`transcribe_with_cloud_asr()` 会把通过了本地 2GB 上传/下载限制的整份音频文件，原样转发给客户端指定的第三方 `asr_api_base`，中间没有额外的大小校验——一旦 N1b 的 SSRF/密钥外带问题被利用，攻击者不仅能拿到 key，还能让服务端把大文件转发出去消耗带宽。属于 #1b 修复后自然解决的衍生问题，不需要单独处理。

## 文档准确性

- **README.md** — 准确。`ASR_API_KEY` 环境变量说明、云端 ASR 后端描述与代码一致（本次会话自己写的，已复核）。
- **docs/agent-api.md** — 有缺口：
  1. `POST /api/agent/analyze` 的字段表遗漏了 `asr_backend`/`asr_api_base`/`asr_api_key`，读者不知道 Agent API 也能选云端 ASR。
  2. `POST /api/agent/analyze/local`（本地文件上传端点）完全没有文档，只写了 URL 分析端点。
  3. Job 持久化、取消语义的描述与代码一致，无需改动。
- **GEMINI.md** — 仅流程性指引，无代码相关表述会过时。
- **docs/references.md** — 定位/参考类文档，本次未发现红旗。

## 验证记录

本次为**只读审查**，三路并行子审查均未修改任何文件：

- 审查范围：`docs/project-review-2026-07-15.md` 的全部 28 条发现逐条复核（对照当前 `main` @ `0bf6de3` 的真实文件内容与行号，不采信原文档的行号）。
- 新增审查：PR #83（durable/cancellable jobs、OCR 阅读视图）与 PR #84（云端 ASR）引入的新代码。
- 文档核对：README.md、docs/agent-api.md、docs/references.md、GEMINI.md 与当前代码逐项比对。
- 未重新跑测试/lint/build（上次会话已确认 PR #84 合并前 877 passed / 1 skipped，前端 297 passed，均绿）。

## 建议处理顺序

1. ~~**立即**：修复 #1 + #1b（服务端 env key 与客户端可控 `api_base`/`asr_api_base` 绑定问题），并给写操作加 CSRF/Origin 防护~~ **2026-07-23 已修复**，见上文。仍建议：撤销/轮换已写入 `.env` 且在对话记录中暴露过的 `ASR_API_KEY`（需在服务商后台操作，代码层面无法完成）。
2. **P1 批次**：#2（本地上传 job_id 契约）、#3（Agent token 与 Web 流程认证统一）、#5（记录主键命名空间）、#7（本地记录重新解析策略）——四项互相独立，可并行开小 PR。
3. **P2 批次**：#8 SSRF allowlist、#9 请求边界、#11 真正可中断的 ASR/LLM worker、#18 下载大小/MIME 限制（连带 N2）、#16 结果 schema 校验、#17 `.env` 加载顺序。
4. **收尾**：#10/#12/#13/#14/#15/#19/#20/#21 的其余项，以及 N1（job 持久化竞态）、docs/agent-api.md 补全。

## 与上次审查的差异

原文档记录的“建议拆分的修复批次”（批次 A-D）在过去 5 天里**几乎没有被执行**——落地的 5 个 PR 修复的都是审查之外发现的新问题（脚本权限是例外，属于批次 A 的一部分），而不是按批次清单推进。如果继续按“发现新 bug 就顺手修”的节奏，批次 A 里最关键的 P0/P1 项目会持续悬而不决。建议下一轮直接按上面「建议处理顺序」开一个专门批次，而不是等下次全项目 review 再发现同样的清单。
