# Vidsight 全项目 Review 记录（2026-07-15）

## 说明

本次审查基于 2026-07-15 工作区的当前状态，包括尚未提交的前端、Agent API、SQLite 和静态构建改动。审查只记录问题，没有修改业务代码。

优先级定义：

- P0：存在密钥泄露、明显安全边界突破或发布阻断风险，应立即处理。
- P1：核心功能已损坏、常见数据可能被覆盖，或官方使用路径会失败，应优先处理。
- P2：可靠性、架构、UI/UX、可访问性或维护性问题，建议近期处理。
- P3：工程质量与体验打磨项，可随迭代处理。

## 结论摘要

项目的自动化基础总体较好：Python 860 项测试通过、前端 295 项测试通过、类型检查和生产构建通过，Python 覆盖率约 90%。当前最需要关注的不是基础语法或测试数量，而是新旧分析 API 切换后的真实集成回归、服务端密钥边界、记录主键设计和移动端导航。

建议先按以下顺序处理：

1. 修复服务端环境 API Key 可被任意 `api_base` 带走的问题。
2. 修复本地上传返回值、Agent token 与 Web 流程不兼容、脚本执行权限三个直接阻断项。
3. 重新设计记录主键，避免跨平台和 B 站分 P 覆盖。
4. 恢复移动端导航，并处理本地记录无法重新解析的问题。
5. 再统一 API、任务取消、请求约束、可访问性和 CI/release 规范。

## P0 — 立即处理

### 1. 服务端环境 API Key 可被客户端指定的 `api_base` 外带

影响：如果服务端配置了 `DEEPSEEK_API_KEY`，调用者可以不提供自己的 key，只把 `api_base` 改成其控制的地址。后端会使用环境 key，并把它放进发往该地址的 `Authorization: Bearer ...` 请求头。只要服务端端口对局域网、VPN、反向代理后的用户或其他服务可达，就可能直接泄露服务端密钥。

证据：

- [web/schemas.py](../web/schemas.py#L17) 的 `resolve_api_key()` 在客户端 key 为空时无条件回退到环境 key。
- [web/schemas.py](../web/schemas.py#L28) 允许客户端在多个请求模型里自由提供 `api_base`。
- [web/summarization.py](../web/summarization.py#L24) 只做字符串拼接，没有 host、scheme 或 allowlist 校验。
- [web/summarization.py](../web/summarization.py#L107) 和 [web/summarization.py](../web/summarization.py#L179) 会把解析后的地址与 key 一起用于请求。
- `/api/models/list`、问答、改写、校对和分析等普通 Web API 没有使用 `VIDSIGHT_AGENT_TOKEN` 保护。

建议：

- 服务端环境 key 只能与服务端固定/allowlist 的 provider base 配对；客户端自定义 base 必须同时提供客户端自己的 key。
- 对 URL 做 `https`、host、端口和 DNS/IP 校验，拒绝 loopback、link-local、私网和云元数据地址；重定向后再次校验。
- 如果支持远程部署，应建立统一认证中间件，而不是只保护 `/api/agent/*`。
- 增加“自定义 `api_base` + 空客户端 key 不得使用环境 key”的回归测试。

## P1 — 核心功能与数据风险

### 2. Web 本地文件上传拿不到 `job_id`，真实流程会轮询 `undefined`

影响：本地上传 API 返回 JSON，但前端封装返回原始 `Response`；调用方却直接读取 `submitted.job_id`。因此实际浏览器流程会把 `undefined` 写入任务状态并请求 `/api/agent/jobs/undefined`。组件测试 mock 直接返回了 `{ job_id }`，掩盖了真实封装错误。

证据：

- [frontend/src/lib/api.js](../frontend/src/lib/api.js#L343) 的 `submitLocalAnalysis()` 使用 `checkedFetch()`，返回 `Response`。
- [frontend/src/components/ProcessingPanel.vue](../frontend/src/components/ProcessingPanel.vue#L338) 把返回值当作已经解析的 JSON，并在 341、342、356 行使用 `submitted.job_id`。
- [frontend/src/components/__tests__/ProcessingPanel.spec.js](../frontend/src/components/__tests__/ProcessingPanel.spec.js#L55) mock 的返回类型与真实函数不一致。

建议：改用 `fetchJson()`（并为大文件上传设置合理超时），同时增加一项不 mock `submitLocalAnalysis()` 返回形状的 API/组件集成测试。

### 3. 配置 `VIDSIGHT_AGENT_TOKEN` 后，Web 自己的解析流程会全部 401

影响：当前 Web URL 解析、本地上传、轮询和取消全部改走 `/api/agent/*`，但前端没有发送 Bearer token。用户只要按文档为 Agent API 启用 token，网页端核心解析功能就会失效。

证据：

- [frontend/src/components/ProcessingPanel.vue](../frontend/src/components/ProcessingPanel.vue#L3) 使用 Agent API 完成 Web 解析流程。
- [frontend/src/lib/api.js](../frontend/src/lib/api.js#L332) 到 354 行的提交、上传、轮询、取消请求均没有 `Authorization`。
- [web/agent.py](../web/agent.py#L299) 在 token 存在时强制校验所有 Agent 路由。
- [README.md](../README.md#L79) 把该 token 描述为可选的 Agent API 鉴权配置，没有提示会破坏 Web。

建议：统一认证模型。可选方案是给整个应用做同源 session/auth；或者把 Web job API 与外部 Agent API 分开，外部路由校验 token，Web 路由使用同源认证。不要把服务端 Agent token直接注入静态前端。

### 4. 官方快速开始和 CLI 当前均因可执行位丢失而失败

影响：`./serve`、`./vidsight`、`./install_local_deps.sh` 和 `./run_tests.sh` 会直接报 `Permission denied`，与 README 的所有主要命令冲突。

证据：当前工作区存在以下 mode change：

- `serve`: `100755 -> 100644`
- `vidsight`: `100755 -> 100644`
- `install_local_deps.sh`: `100755 -> 100644`
- `run_tests.sh`: `100755 -> 100644`
- `cli/download.py`: `100755 -> 100644`
- `frontend/src/tokens.css`: `100755 -> 100644`（CSS 本来不需要执行位，可保持 644）

实际运行 `./serve` 已复现 `Permission denied`。README 在 [README.md](../README.md#L21)、[README.md](../README.md#L34) 和 [README.md](../README.md#L62) 均使用直接执行形式。

建议：恢复脚本入口的 `755`，CSS 保持 `644`；CI 增加 `test -x serve`、`test -x vidsight` 等检查。

### 5. 记录主键没有平台命名空间，跨平台内容和 B 站分 P 会互相覆盖

影响：数据库以平台原始 `external_id` 直接作为全局主键。不同平台出现相同数字 ID 时，后一条会覆盖前一条；B 站同一 BV 的不同分 P 必然使用相同主键，因此解析 `?p=1` 与 `?p=2` 会互相覆盖。归档目录也复用该 ID，资源同样可能混在一起。

证据：

- [web/analysis.py](../web/analysis.py#L103) 把 `info.external_id` 直接设为 `entry_id`。
- [web/library.py](../web/library.py#L365) 使用该 ID 插入，并在冲突时执行整行更新。
- [platforms/extractors/bilibili.py](../platforms/extractors/bilibili.py#L123) 的 `external_id` 只有 BV 号；`page_no` 只放在 metadata。
- 抖音、网易云、Twitter、知乎等适配器也都使用各平台原始数字/字符串 ID，没有统一 namespace。

建议：区分 `storage_id` 与 `external_id`。主键建议采用稳定组合，例如 `platform:external_id`，B 站再包含 `page_no/cid`。提供数据库迁移与旧深链兼容层，并覆盖跨平台同 ID、B 站多 P、归档目录迁移测试。

### 6. 720px 以下隐藏了唯一导航，手机端无法进入内容库或设置，也无法从深链返回

影响：移动端首页本身布局正常，但侧栏在 720px 以下被完全隐藏，页面没有底部导航、顶栏菜单或抽屉替代。用户只能留在当前屏幕；直接打开设置、内容库或工作台深链时也缺少返回路径。

证据：

- [frontend/src/panels.css](../frontend/src/panels.css#L706) 直接将 `.vs-side` 设置为 `display: none`。
- 导航入口只存在于 [frontend/src/App.vue](../frontend/src/App.vue#L287) 的侧栏底部。
- 390×844 真实浏览器截图确认页面无任何内容库、设置或返回入口。

建议：增加移动端顶栏或底部导航，至少包含新建、内容库、设置和返回；工作台操作应折叠为可触达的移动菜单。增加 390px 端到端导航测试。

### 7. 本地上传记录的“重新解析 / 重新 ASR”必然失败

影响：本地记录只保存原文件名作为 `source_url`，原始上传文件在任务结束后被删除，也没有被归档。重新解析接口把该文件名当 URL 再提交，resolver 无法解析；但工作台仍对所有记录显示这两个操作。

证据：

- [web/analysis.py](../web/analysis.py#L303) 到 314 行保存本地记录时，`source_url` 是 `filename`，没有持久化文件路径。
- [web/agent.py](../web/agent.py#L289) 到 295 行在 job 结束时删除临时文件。
- [web/app.py](../web/app.py#L280) 与 [web/app.py](../web/app.py#L292) 只用存储的 `source_url` 创建新 URL job。
- [frontend/src/components/WorkbenchPanel.vue](../frontend/src/components/WorkbenchPanel.vue#L470) 对所有记录展示重新解析与重新 ASR。

建议：要么持久化本地源文件并用专用 local job 重跑，要么对 `platform=local` 隐藏/禁用操作并明确说明“原文件未保留，请重新上传”。

## P2 — 安全、可靠性、架构与体验

### 8. 通用 URL 解析和播放列表接口存在 SSRF/内网探测面

影响：yt-dlp fallback 接受任意 `http/https` host，播放列表接口也把用户 URL直接交给 yt-dlp。服务端可被诱导访问 loopback、内网服务、云元数据地址或重定向后的私网地址。封面/图像归档同样只检查 scheme，不检查目标 IP。

证据：

- [platforms/extractors/ytdlp.py](../platforms/extractors/ytdlp.py#L13) 对任意带 netloc 的 HTTP(S) URL 返回匹配。
- [web/app.py](../web/app.py#L713) 的播放列表接口没有目标地址限制。
- [core/archive.py](../core/archive.py#L100) 和 [core/archive.py](../core/archive.py#L140) 只限制 scheme。

建议：做统一 outbound URL policy，并在解析、DNS、每次重定向和最终连接地址四个阶段校验；对归档响应增加 MIME、大小、下载时间和扩展名白名单。

### 9. 请求模型几乎没有边界约束，容易造成资源滥用和异常状态

影响：`max_tokens`、`max_input_chars`、`chunk_chars`、`request_timeout`、`temperature`、`key_point_count`、`work_dir` 等均可由 API 客户端任意传入。攻击或误配置可触发超大 LLM 成本、极长超时、大量 chunk、任意目录创建或不符合 provider 要求的参数。列表接口的 `limit/offset` 也没有 FastAPI 边界。

证据：

- [web/schemas.py](../web/schemas.py#L28) 到 61 行字段没有 `Field(ge/le/max_length)` 或 validator。
- [web/analysis.py](../web/analysis.py#L369) 会对客户端提供的 `work_dir` 执行 `mkdir(parents=True)`。
- [web/app.py](../web/app.py#L563) 直接接受未约束的 `limit/offset`。

建议：为请求大小、文本长度、数值区间、枚举和路径加服务端约束；隐藏内部运维字段（如 `work_dir`、`keep_files`）或移出公共请求模型。

### 10. 2GB 上传上限与前端 30 秒默认超时不匹配

影响：后端默认允许 2GB 文件，但 Agent 本地上传在服务器完整接收文件后才返回 job id；前端 `checkedFetch()` 默认 30 秒会主动中止较慢上传。即使修复 JSON 返回值，大文件仍会频繁得到误导性的“请求超时”。

证据：

- [web/agent.py](../web/agent.py#L32) 默认限制为 2GB。
- [web/agent.py](../web/agent.py#L364) 到 379 行同步接收完整文件后才返回。
- [frontend/src/lib/api.js](../frontend/src/lib/api.js#L158) 默认超时 30 秒；本地上传没有覆盖该值。

建议：上传请求使用独立长超时或不设固定超时，显示真实上传进度；更理想的是分块/可恢复上传，并把上传与分析状态分开。

### 11. 取消/超时无法真正停止线程池中的 ASR 和 LLM 工作

影响：`future.cancel()` 不能终止已经运行的 executor 线程。用户取消、SSE 断开或 30 分钟 job timeout 后，模型下载、ASR 或 LLM 请求仍可能继续消耗 CPU、网络和额度；清理临时目录还可能与后台线程竞争。代码注释只提到 ASR，但相同问题也适用于在线程池内执行的 LLM 总结。

证据：

- [web/analysis.py](../web/analysis.py#L133) 到 161 行使用 executor，并在断连时只调用 `future.cancel()`。
- [web/analysis.py](../web/analysis.py#L270) 到 297 行本地 ASR 采用相同模式。
- [web/analysis.py](../web/analysis.py#L418) 到 426 行 LLM 总结也在线程池执行。
- [web/agent.py](../web/agent.py#L237) 与 263 行使用 30 分钟 `wait_for()`；取消 coroutine 不会杀死底层线程。

建议：为下载、ASR、LLM 引入显式 cancellation token；长耗时转写可放独立 worker 进程以支持终止。清理必须等待 worker 确认退出。

### 12. 普通 Web API 与 Agent API 重复，已经发生实现漂移

影响：项目同时保留 SSE `/api/analyze*` 和 job `/api/agent/analyze*` 两套提交、上传、错误处理与配置转换路径；Web 已改用 Agent API，但旧封装仍存在。本地上传返回类型错误、token 不兼容正是这种重复造成的真实回归。

证据：

- [web/app.py](../web/app.py#L458) 和 [web/app.py](../web/app.py#L465) 保留 SSE 路由。
- [web/agent.py](../web/agent.py#L315) 和 [web/agent.py](../web/agent.py#L329) 提供第二套 job 路由。
- [frontend/src/lib/api.js](../frontend/src/lib/api.js#L195) 到 216 行仍保留 SSE wrapper，332 行后又有 Agent wrapper。

建议：确定一个统一的 application service 与 job contract；HTTP/SSE/Agent 只做薄适配。删除未使用路径前先提供迁移说明和端到端测试。

### 13. 设置页切换 provider 会被误判成“未保存更改”

影响：切换 provider 时 active ID 已立即写入 localStorage，但同步表单值会触发 deep watch，把页面标成 dirty。用户随后进入内容库会看到“有未保存的配置更改”，即使没有编辑字段。真实浏览器已复现。

证据：

- [frontend/src/components/SettingsPanel.vue](../frontend/src/components/SettingsPanel.vue#L71) 的 deep watch 对任何 form 变化设置 dirty。
- [frontend/src/components/SettingsPanel.vue](../frontend/src/components/SettingsPanel.vue#L144) 切换 provider 时没有启用 `suppressDirty`。
- [frontend/src/router.js](../frontend/src/router.js#L45) 在离开设置页时弹原生 confirm。

建议：程序化加载 provider 时暂停 dirty tracking，或保存 `initialSnapshot` 后比较用户实际编辑内容；provider 切换本身应定义为导航状态而不是未保存表单。

### 14. 问答对长内容只取开头，后半段问题会静默答错

影响：总结使用了 map-reduce，但单记录问答只截取正文前 `max_input_chars`（默认 20,000 字）。用户询问后半段内容时，模型会误以为原文没有信息，界面也没有提示上下文被截断。

证据：[web/summarization.py](../web/summarization.py#L453) 的 `answer_question()` 在 465 行直接执行头部切片。

建议：基于段落/字幕建立 FTS 或 embedding 检索，按问题选取相关上下文，并在回答里提供时间戳引用；至少先明确提示“只检索了部分内容”。

### 15. 超长总结会静默丢弃 60 个 chunk 之后的内容

影响：超过约 420k 字符时只总结前 60 段，仅写 warning 日志，最终 UI 仍表现为完整总结。对于长直播、课程合集或 OCR 文档，会产生完整性错觉。

证据：[web/summarization.py](../web/summarization.py#L427) 到 450 行。

建议：在结果 metadata/UI 中标记截断范围，或者采用层级 map-reduce 覆盖全部 chunk；把最大调用数变成可见、可估算的产品限制。

### 16. LLM 结构化结果缺少服务端 schema 校验

影响：总结、改写和校对主要依赖 prompt 要求 JSON；解析成功后没有验证字段类型、长度或时间戳结构。`rewrite/commit` 还接受任意 `dict` 并直接持久化。模型返回合法但形状错误的 JSON 时，前端可能显示空白、类型异常或异常大的数据。

证据：

- [web/summarization.py](../web/summarization.py#L386) 解析 JSON 后直接返回。
- [web/schemas.py](../web/schemas.py#L107) 的 `RewriteCommitRequest.summary` 是无约束字典。
- [web/app.py](../web/app.py#L369) 到 385 行直接保存该字典。

建议：定义 `SummaryResult`、`Chapter`、`SubtitleLine` 等 Pydantic 模型，做长度、数量、类型和时间戳校验；对模型输出进行可控修复或返回明确错误。

### 17. `.env` 加载会覆盖显式环境变量，且依赖启动目录

影响：应用 import 时手工读取当前工作目录的 `.env`，并无条件写入 `os.environ`。命令行、systemd、Docker 或 CI 显式设置的变量可能被旧 `.env` 覆盖；从不同目录启动又可能加载不到或加载错误文件。

证据：[web/app.py](../web/app.py#L13) 到 35 行。

建议：使用明确的配置层级（显式环境变量 > `.env` > 默认值），从项目根目录或显式路径加载，并避免在模块 import 阶段产生全局副作用。

### 18. 归档图片没有响应大小/MIME 限制，且原样扩展名挂到同源静态目录

影响：远端可返回超大内容导致内存/磁盘消耗；非图片内容可能按 URL 扩展名写入 `/static/archives` 并由同源服务提供。结合浏览器本地存储的 API key，应避免任何潜在同源主动内容。

证据：[core/archive.py](../core/archive.py#L95) 到 123 行使用 `resp.read()` 一次性读取，扩展名来自远端 URL，未检查 Content-Type 或最大长度。

建议：流式下载，限制每文件/总任务大小，只接受白名单图片 MIME，并根据已验证 MIME 生成固定扩展名；静态归档最好使用独立无凭证 origin 或强制 `Content-Disposition`/CSP。

### 19. 新窗口打开外部来源未显式隔离 opener

影响：`window.open(url, "_blank")` 打开不受信任平台页面时没有显式 `noopener,noreferrer`，存在反向控制 opener 的兼容性风险。

证据：[frontend/src/lib/ui.js](../frontend/src/lib/ui.js#L78)。

建议：使用 `window.open(url, "_blank", "noopener,noreferrer")`，并将返回窗口的 `opener` 置空；对 URL scheme 做白名单校验。

### 20. 键盘与屏幕阅读器可访问性不完整

影响：主要鼠标流程可用，但多处交互元素是仅 click 的 `div/span`，模态框和抽屉缺少完整语义与 focus management。键盘用户无法访问历史记录、品牌返回、字幕逐句跳转和部分高亮跳转；打开改写弹窗时也不一定获得焦点。

证据示例：

- [frontend/src/App.vue](../frontend/src/App.vue#L208) 的品牌和 [frontend/src/App.vue](../frontend/src/App.vue#L249) 的历史项是 click-only `div`。
- [frontend/src/components/ReadingPanel.vue](../frontend/src/components/ReadingPanel.vue#L369) 的时间锚点与字幕行是 click-only `div/span`。
- [frontend/src/components/WorkbenchPanel.vue](../frontend/src/components/WorkbenchPanel.vue#L769) 的亮点行缺少键盘处理。
- [frontend/src/components/RewriteModal.vue](../frontend/src/components/RewriteModal.vue#L76) 缺少 `role=dialog`、`aria-modal`、焦点陷阱和关闭后的焦点恢复；组件 mount 时通常 `open=false`，第 20 行的首次 focus 不会在之后打开时重跑。
- [frontend/src/components/ChatDrawer.vue](../frontend/src/components/ChatDrawer.vue#L163) 也缺少 dialog/complementary 语义和焦点陷阱。
- iframe 缺少 `title`，部分图片缺少有意义的 `alt`，多个图标按钮只依赖 Material Symbols 文本作为名称。

建议：优先使用原生 `button/a`；补齐 dialog/drawer 的 focus trap、Escape、初始焦点和焦点恢复；为 iframe、图片、图标按钮提供本地化 accessible name；加入 axe 或 Playwright accessibility 检查。

### 21. 路由状态与屏幕状态双轨，所有大面板常驻挂载

影响：Vue Router 的 route component 都是空组件，实际显示由 `store.activeScreen + v-show` 控制。Home、Library、Processing、Workbench、Settings 始终挂载，组件的 observer、全局事件、自动恢复任务和数据状态会在不可见时继续存在。路由同步逻辑也分散在 router guard、App `afterEach` 和 `showScreen()`，增加竞态与深链回归概率。

证据：

- [frontend/src/router.js](../frontend/src/router.js#L5) 明确使用空 route component。
- [frontend/src/App.vue](../frontend/src/App.vue#L324) 到 400 行用 `v-show` 常驻五个屏幕。
- [frontend/src/components/ProcessingPanel.vue](../frontend/src/components/ProcessingPanel.vue#L486) mount 后会主动恢复任务，即使用户打开的是其他 route。

建议：让 Router 成为屏幕单一事实源，用真正的 route components 与必要的 `KeepAlive`；把长任务状态放入专门 job store/service，而不是依赖隐藏组件生命周期。

### 22. 单文件与单模块体积过大，职责边界开始模糊

当前主要热点：

- `web/library.py`: 859 行
- `frontend/src/components/WorkbenchPanel.vue`: 855 行
- `web/app.py`: 810 行
- `frontend/src/components/SettingsPanel.vue`: 769 行
- `frontend/src/components/ProcessingPanel.vue`: 699 行
- `web/summarization.py`: 705 行
- `frontend/src/lib/api.js`: 390 行

影响：路由、序列化、任务编排、持久化和产品交互交叉在少数文件里，导致 review 难度、回归范围和 mock 测试比例上升。本地上传返回类型错误就是 API contract 没有被类型系统/集成测试覆盖的例子。

建议：

- 后端拆成 route/controller、job service、analysis service、repository、outbound client 和 domain schema。
- 前端按 feature 拆分 `analysis-jobs`、`library`、`settings/providers`、`workbench`，API 返回值使用 TypeScript 类型或运行时 schema。
- 组件测试保留，另补少量不 mock 网络层的 contract/e2e 测试。

## P3 — 工程质量与产品打磨

### 23. CI 缺少类型检查，lint 在 CI 中会自动修改源码

影响：`npm run typecheck` 本地通过但 CI 没有执行；`npm run lint` 实际带 `--fix`，CI 应做的只读校验变成了临时修复，可能掩盖未提交的格式/规则问题。

证据：

- [package.json](../package.json#L8) 的 lint 命令包含 `--fix`。
- [.github/workflows/tests.yml](../.github/workflows/tests.yml#L53) 调用该命令，但没有 typecheck step。

建议：拆成 `lint`（只读、`--max-warnings=0`）和 `lint:fix`；CI 增加 `npm run typecheck`、格式检查和 mode-bit smoke test。

### 24. 当前 ESLint 有 16 个 warning

包括未使用变量/导入，以及 `ChatDrawer.vue` 的 `v-html` 警告。正常消息路径先 escape 再做受限 Markdown 渲染，当前没有发现直接由模型回答触发的 XSS，但保存到 localStorage 的 HTML 会被重新信任，建议继续减少 raw HTML 面。

建议：让 lint warning 在 CI 失败；用 tokenized/VNode Markdown renderer 替代 `v-html`，或统一通过成熟 sanitizer。

### 25. 版本号不一致

影响：Python package 是 `0.1.0`，UI 固定显示 `V2.4.2`，README 没有统一 release source。用户、日志、issue 和升级判断会混乱。

证据：

- [pyproject.toml](../pyproject.toml#L3)
- [frontend/src/App.vue](../frontend/src/App.vue#L311)

建议：建立单一版本源，在构建时注入前端；明确 SemVer 与 changelog/release 流程。

### 26. Docker 构建依赖 `uv:latest`，可复现性和供应链固定不足

证据：[Dockerfile](../Dockerfile#L10) 使用 `ghcr.io/astral-sh/uv:latest`。

建议：固定已验证版本或 digest，并配合 Dependabot/Renovate 更新。

### 27. 测试在 Python 3.14 下产生 609 个 ResourceWarning

主要来源是测试代码直接使用 `with sqlite3.connect(...)`；SQLite connection context manager只管理 transaction，不自动 close。应用自己的 [web/library.py](../web/library.py#L31) 已有正确的 close wrapper，因此这不是当前生产连接泄漏，但大量 warning 会淹没真正异常。

建议：测试统一使用 closing/contextmanager fixture，并在 CI 逐步启用 `-W error::ResourceWarning`。

### 28. 空状态和设置页仍可进一步改善产品体验

- 内容库空状态只提示“回到首页粘贴一个链接”，没有直接 CTA。
- 设置页信息密度高，混用中文、英文和缩写，9–12px 辅助文本较多；建议为 API Base、temperature、ASR backend、Cookie/同步凭证增加短说明、验证状态和“测试连接”。
- 浏览器本地保存 API Key、Cookie、Notion/飞书凭证是产品设计的一部分，但设置页应明确说明风险、提供一键清除，并区分“浏览器已配置”和“服务端环境已配置”。
- 首页视觉层级、桌面空状态、深浅主题和 390px 主输入区表现总体清晰；移动端导航是当前最大体验断点。

## 验证记录

本次已执行：

- `uv run pytest -q`：860 passed，1 skipped。
- `npm test -- --reporter=dot`：23 个测试文件、295 项测试全部通过。
- `npm run typecheck`：通过。
- `uv run ruff check .`：通过。
- `npx eslint frontend/src`：0 error，16 warning。
- `npx vite build --outDir /tmp/vidsight-review-dist --emptyOutDir`：通过；JS 约 216.90 kB（gzip 73.83 kB），CSS 约 38.95 kB（gzip 8.33 kB）。
- `npm audit --omit=dev`：生产依赖 0 个已知漏洞。
- Python coverage：总计约 90%；薄弱区主要是 `core/ocr.py`（23%）、`core/asr.py`（58%）、`web/agent.py`（75%）、`web/summarization.py`（79%）。
- 真实 Chromium：检查 1440×900 的首页、内容库、设置页，以及 390×844 首页；页面无 console error，确认移动端导航缺失与 provider 切换 dirty 误报。
- `git diff --check`：通过。

## 建议拆分的修复批次

### 批次 A：阻断与安全

- 环境 key 与 provider base 绑定，统一 outbound URL policy。
- 修复本地上传 JSON contract。
- 统一 Web/Agent 认证。
- 恢复脚本执行权限。

### 批次 B：数据模型与核心体验

- 引入 namespaced storage ID 和迁移。
- 处理 B 站多 P。
- 定义本地源文件保留/重跑策略。
- 增加移动端导航。

### 批次 C：架构与可靠性

- 合并两套分析 API contract。
- 把 job 状态移入独立 store/service。
- 增加请求 schema、结果 schema、上传和取消边界。
- 为长内容问答增加检索。

### 批次 D：质量与 UI/UX

- 可访问性修复与浏览器 e2e。
- CI typecheck/lint/mode 检查。
- 版本统一、Docker 依赖固定、warning 清理。
- 设置说明、连接测试、凭证状态与空状态 CTA。
