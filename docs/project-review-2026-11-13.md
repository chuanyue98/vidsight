# Vidsight 全项目审计（2026-11-13）

本轮以开始审计时的实际工作区为基线，覆盖 CLI、core、各平台提取器、Web/Agent API、数据库、Vue 前端、测试、构建部署配置、当前文档及独立 video 子项目。未把已有未提交改动算成本轮成果，未提交或推送代码，未迁移实际 library.db，未删除本机媒体、模型、Cookie 或历史审计资料。

这里列出的是本轮确认的问题与仍需决定的事项，不代表测试通过后已不存在任何缺陷。第三方压缩库、字体和生成产物按来源与使用关系检查，没有逐字审计其上游实现。

## 已直接修复的 25 类问题

| # | 原问题与结果 | 主要位置 |
| --- | --- | --- |
| 1 | “重新解析/重新 ASR”仍可能命中旧结果。显式重跑现统一设置 force，force_asr 也跳过复用并覆盖源字幕。 | web/app.py；web/analysis.py；web/agent.py |
| 2 | CLI 总结读取顶层 summary，与实际 SSE 的 done/payload 协议不符。现按真实协议取完整记录，保留进度与错误，使用统一参数解析器。 | cli/client.py |
| 3 | 已有转写文本曾被上传到媒体 ASR 接口。--transcript-file 现始终走本地文本流程；仅连接尚未建立的故障允许自动本地降级，流中断不重复分析。 | cli/client.py；相关 CLI/E2E 测试 |
| 4 | --db-path 被环境变量覆盖，甚至被转交给另一个运行中的服务器。显式数据库现优先，并直接本地执行。 | cli/ask.py、export_cmd.py、list_cmd.py、search.py、summarize.py |
| 5 | 以 .mp4/.mp3 等结尾的 HTTP URL 被当作不存在的本地文件。现在先区分 URL 和文件路径。 | cli/summarize.py；cli/transcribe.py |
| 6 | CLI/Web 使用不同的记录 ID，CLI 丢失作者、封面、图片、区块和内容类型。新记录统一 ID 生成及媒体 SHA-256，文本按内容散列，保留原始元数据和 LLM 时间戳输入。 | cli/summarize.py |
| 7 | FTS 将 BM25 和窗口统计放进同一查询，SQLite 报错后静默退回 LIKE，相关度排序实际失效。现分开统计和取页；空页也保留正确 total。 | web/library.py |
| 8 | 两字等短查询搜不到只存在于摘要中的关键词；CLI 另有一套忽略 offset、通配符转义和 total 的补偿 SQL。现在统一使用仓储搜索。 | web/library.py；cli/search.py |
| 9 | 内容库“最早优先”参数被后端忽略。现支持新旧排序并增加稳定次序；HTTP 分页限制为 limit 1–500、offset 非负；数据库初始化支持缺失的父目录。 | web/library.py；web/app.py |
| 10 | 批量导出只捕获仓储异常，却调用会转换成 HTTPException 的包装器，真实缺失记录无法跳过。现直接调用仓储；请求体类型错误返回 422。 | web/app.py；web/schemas.py；tests/test_batch_export.py |
| 11 | 上传表单内部创建 Pydantic 模型失败会报 500，Agent 还可能先留下文件再校验。现返回标准 422，并在落临时文件前验证配置。 | web/schemas.py；web/app.py；web/agent.py |
| 12 | 上传协程被取消和排队中的本地任务被取消会泄漏文件。现覆盖取消异常并在排队任务结束时回收其文件。 | web/agent.py |
| 13 | 并发持久化可能让较旧 running 快照覆盖 done/cancelled。现按任务串行写入，在锁内取得最新快照；轮询也返回前端已使用的 ASR/下载进度字段。 | web/agent.py |
| 14 | 本地 ASR 多处 mkdtemp 无清理；自定义目录若名字包含 vidsight-asr- 还可能被误删。现自动目录有明确生命周期，用户指定目录保留；本地进度不再持有线程锁跨越 yield。 | core/asr.py；web/analysis.py |
| 15 | 图片“流下载”仍缓存全部分块再 join。现流写同目录临时文件，成功后原子替换，超限/失败不破坏旧文件；下载子进程异常终止后会 wait 回收；命令查找的项目根目录也已纠正。 | core/net.py |
| 16 | 域名后缀匹配会接受 attackerzhihu.com 等，导致错误路由并可能发送平台 Cookie；端口又可能使合法域名失配。现按 HTTP(S) hostname 标签边界匹配；Netscape #HttpOnly_ Cookie 不再被当注释丢弃。 | core/net.py；四个平台提取器；platforms/cookies.py |
| 17 | 归档图片直接沿用远程 URL 扩展名，可能在同源静态目录生成 .html。现只保留常见图片扩展名，其余落为 .jpg。 | core/archive.py |
| 18 | 小红书主页缺失 external_id，多个主页可能共用 xiaohongshu:local；基础 HTML helper 恒返回空；播放列表直接调用全局 yt-dlp。现分别补稳定主页 ID、接共享 HTML 解析器、使用当前解释器的 yt-dlp。 | platforms/extractors/xiaohongshu.py、ytdlp.py；platforms/base.py |
| 19 | 自定义 LLM 路径被强加 /v1；空/非字符串 content 形成后续类型错误；分块忽略拼接空格；校对返回 null/空文本可能损坏原字幕。现分别保留自定义路径、返回有类型的失败、计入分隔符、保留有效原文。 | web/summarization.py |
| 20 | 改写撤销只有 overview 快照，父组件甚至未传原数据；关闭保存态不刷新；重新打开/切换记录可能出现旧结果。现保存完整摘要快照、保留原 mode、刷新已保存结果，并丢弃旧请求的迟到 UI 更新。 | RewriteModal.vue；App.vue；web/app.py |
| 21 | 切换两个 iframe 视频时播放器 URL 不更新；播放器消息被限制为应用自身 origin，拒绝真实外部播放器。现监听视频地址，验证实际 iframe 窗口及其精确 origin，支持 0 秒回放，并重置图片失败态。 | WorkbenchPanel.vue；App.vue |
| 22 | 取消批量删除后按钮永久锁住；旧列表解析请求能覆盖新请求的错误/加载态。现正确解锁和隔离过期响应，并防止首屏加载期间重复翻页。 | LibraryPanel.vue；CollectionPanel.vue |
| 23 | 确认弹框位于 #app 内，却把整个 #app 设为 inert，真实浏览器中可能连弹框一起禁用；结束时还会清掉原先已有 inert。现仅隔离祖先链上的兄弟节点，并只恢复本次修改的节点。 | frontend/src/lib/ui.js |
| 24 | 详情加载失败调用未导入的 reportError；校对状态没有同步到全局路由保护，导航失败仍执行 afterEach 屏幕同步。现补齐错误处理与状态，并在切屏前检查校对保护。 | App.vue；ReadingPanel.vue |
| 25 | 清理无实际作用的 FunASR 超时常量/时间记录；补忽略 coverage、egg-info、缓存及 Docker 中的 agent 工作状态；修正静态构建脚本工作目录、当前 API 文档、ASR 默认值及隐私说明；测试隔离真实服务凭证。 | core/asr.py；忽略文件；scripts/build-static.sh；README/CONTRIBUTING/docs；tests/conftest.py |

兼容性说明：分页非法值现在是 422；新 CLI 记录采用与 Web 一致的 ID；旧记录没有自动改名。批量导出继续跳过不存在的记录。主动重跑会真正执行转写/总结，可能使用所配置服务的额度。

## 待审的 19 项

优先级按当前代码影响排序。P1 中的网络和认证问题在纯本机、单用户部署下风险较低；一旦被其他设备访问，不能只靠 Agent Token 判断安全。

| 编号 | 级别 | 发现与证据 | 建议及需要决定的内容 |
| --- | --- | --- | --- |
| R01 | P1 | 出站访问缺少统一策略。core/net.py 的 check_url_safety 只校验部分字面 IP，不解析 DNS、不校验各次重定向；若干提取器和 yt-dlp 路径直接联网。离线检查已确认 http://2130706433/、http://localhost./ 能通过当前 guard；没有实际请求这些地址。合法域名重定向也可能跨站携带手工 Cookie。 | 决定是否支持任意公网 URL、内网媒体和本地模型服务，再统一域名/IP、重定向和凭证转发规则；零散补某一入口不能覆盖整个调用链。 |
| R02 | P1 | Agent Token 不是全站鉴权，web/agent.py 的同源请求豁免可被非浏览器伪造 Origin；中间件还信任 X-Forwarded-Host。隔离 TestClient 中，无 Token 请求为 401，加匹配 Origin 后进入处理器并返回 404。其他内容库/模型接口本来也不要求 Token。 | 明确长期保留本机单用户，还是支持远程访问。后者应统一全部 API 的认证和可信代理配置；当前文档已明确 Token 的实际边界，没有贸然改变 Web 登录体验。 |
| R03 | P1 | LLM JSON 只有“可解析”检查，RewriteCommitRequest.summary 仍是任意 dict。key_points、chapter_outline 等若返回错误类型，可能写入数据库，随后使 Vue 的 map 或导出失败；字幕校对还按位置对齐模型返回的多行结果。 | 决定严格拒绝、规范化修复、还是保留 raw 并降级的策略，再给生成、保存、读取和旧数据统一 schema；仅检查 overview 不够。 |
| R04 | P1 | ASR/LLM 使用线程池，取消协程不能停止已运行的线程；本地任务取消后仅有固定 5 秒删除宽限。URL 临时目录注册又以内容 entry_id 为键，同一内容并发时无法完整区分每次执行。 | 选择可终止的独立 worker/进程，或合作取消协议，并按执行 ID 管理目录。此轮修复了上传/排队泄漏和用户目录误删，没有声称已经停止后台算力或收费调用。 |
| R05 | P1 | 归档目录 _safe_id 通过删除标点编码，非一一对应；不同原始 ID 可能映射同目录。旧裸 ID、旧 CLI web_hash/短哈希与新规范 ID 也仍可并存，旧记录重跑可能产生新条目。 | 需要数据库和归档路径一起迁移。决定规范 ID、兼容别名及冲突处理后再做可回滚迁移；未改实际 library.db 和归档。 |
| R06 | P1 | 批量导出中的“视频附件”实际是名为 .mp4、内容仅为 (archived) 的占位文件，见 web/app.py export_batch。 | 决定只导出文本并移除假附件，还是支持真实媒体 ZIP。后者需要磁盘/流式打包和大小限制，不能直接把大视频装入当前内存 ZIP。 |
| R07 | P2 | pyproject.toml 安装了 vidsight console script，但模型清单和 Web 静态资源在包目录外/未配置为包数据；当前 egg-info/SOURCES.txt 也没有 models/manifest.json 或 static 资源。源码 checkout 正常不等于 wheel 安装可用。 | 决定正式支持 wheel/uv tool 安装还是只支持 checkout。若支持前者，需要资源打包、可写数据目录和安装后冒烟测试，避免在 site-packages 下写模型。 |
| R08 | P2 | core/models_store.py 顶层 import fcntl，原生 Windows 无法导入该模块；整个 core 包会间接导入它。 | 明确受支持平台是 Linux/WSL/macOS，还是包括原生 Windows。后者需要跨平台文件锁和 Windows CI；本轮验证环境是 WSL/Linux。 |
| R09 | P2 | JobManager 的活动任务保存在单进程内存，启动恢复会把数据库中全部 queued/running 标成中断。多 worker/多实例不能可靠共享取消、恢复与任务状态。队列只限制执行并发，未限制排队数量；读取持久化任务仍可能在事件循环中访问 SQLite。 | 决定明确限定单 worker，还是采用共享任务队列、租约和背压。不要直接把 --workers 参数当作可扩容方案。 |
| R10 | P2 | 同一能力有多套配置/编排：core/main.py 与 cli/summarize.py；SSE 与 Agent；URL 与本地上传 Form 字段不完全一致。本地上传不接收部分 allow_asr/work_dir 等参数；Web/Agent 接受 keep_files 但未实现。 | 确定公开 API 与兼容期，再合并服务及配置构造器。已修真实契约错误并标注 keep_files 限制，没有直接删除旧端点或把上传参数静默改成另一种含义。 |
| R11 | P2 | 前端长操作仍有独立的生命周期缺口：checkedFetch 默认 30 秒但后端问答默认 60 秒、校对 120 秒；超时在响应头返回后清掉；ChatDrawer 的 Promise.race 取消未传到实际 fetch；TranscriptPanel 的批量取消要等下一条事件。设置页迟到的模型请求也可能重启轮询或覆盖另一个 Provider 的选项。 | 统一长操作的请求取消、结果代次和时间预算；决定问答/校对继续请求响应还是变成持久任务。建议作为独立前端异步流程改造，避免只延长某一个 timeout。 |
| R12 | P2 | Router 和 activeScreen 双轨，多个隐藏面板仍常驻，Reading/Library 都注册全局 / 快捷键；首页 LLM 就绪提示直接从 localStorage 的非响应式 computed 读取。 | 决定以 Router 为屏幕状态来源，或保留面板常驻并明确激活生命周期；然后统一快捷键和响应式配置。此轮只修了明确的失败导航、校对和迟到响应。 |
| R13 | P2 | archive_content 只识别 bilibili/douyin/ytdlp 等固定平台名，但通用提取器实际返回 Youtube 等 extractor 名；有源字幕、未走 ASR 的通用视频可能不归档。媒体 URL 的过期、真实容器格式与 video.mp4 固定命名也未统一。 | 建议由内容能力/实际文件类型决定归档，而不是平台字符串。需要明确“归档”是否包含所有受支持视频、原文件还是转封装文件。 |
| R14 | P2 | 模型 verify 主要依赖 marker 和约 ±20% 体积，不能发现等大小损坏；FunASR worker/cache 没有实际闲时卸载策略，抖音用户列表缓存没有全局容量上限。 | 决定校验强度（清单校验和或可加载性）及内存/缓存预算。已去掉不存在的超时逻辑遗留常量，没有以删模型/缓存来猜测使用需求。 |
| R15 | P2 | Notion/飞书同步分别截到 99/50 blocks，正文、章节可能不完整；重复同步创建新文档，没有远端记录映射。Obsidian 同名文件用秒级时间后缀，密集重复同步可能冲突。 | 决定超长内容分页、更新同一远端记录还是保留版本、部分成功如何展示；需要按真实服务协议和幂等需求实现，不直接改变用户笔记结构。 |
| R16 | P2 | created_at 是 SQLite UTC 文本，部分前端直接 new Date(无时区字符串)，可能当成本地时间；Workbench 的解析时间在缺失字段时回退为当前时间。分类/平台标签和 profile 文档类型的前后端集合也不完全一致，超过两位分钟的亮点时间戳解析规则不一致。 | 统一时间序列化、存量兼容和共享展示契约，再补不同时区/长视频用例。日期筛选按服务器 UTC 还是用户时区，也需要明确。 |
| R17 | P2 | video/ 子项目 tsc 通过，但 npm run lint 被 Grain.tsx:11 的 @remotion/no-background-image 拦住；Composition.tsx:76 有全局 scale(1.5) 和固定平移，可能是特定取景需求。 | 需要决定该宣传片是否仍维护，并确认预期画面后再替换噪点实现、调整构图或配置规则；没有为过 lint 改动画效果或简单禁用规则。 |
| R18 | P3 | 清理候选：core/main.py 的旧 CLI 仍从 core 导出；register_match_extract、extract_numeric_id_from_url 没有项目内调用；cover_task/_transcribe_remote_content 主要由测试直接调用。vidsight-code-audit/ 还跟踪了第三方压缩库、字体及一份 ZIP；CODE_WIKI 和多份历史计划存在时间跨度。 | 确认外部调用兼容和历史资料保留需求后删除/归档。测试有引用不等于线上使用，项目内无引用也不能证明外部无人使用。 |
| R19 | P3 | 构建与环境策略不完全统一：CI Node 24、Docker Node 22、本机 Node 26；Docker 使用 uv:latest；uv 配置缓存位于 .uv-cache，但 BuildKit 挂载的是 /root/.cache/uv。video 的 starter README/元数据与根项目也不同。 | 决定支持矩阵、工具版本固定方式、是否保留独立视频包，再统一配置。依赖兼容检查通过，但本轮没有声称完成跨版本、Docker 或供应链审计。 |

## 验证结果

- 基线：Python 1352 passed、2 skipped；前端 440 passed；两端既有 lint/typecheck 通过。
- 最终：Python **1393 passed、2 skipped**；本轮增加 **41** 个 Python 回归用例。
- 最终：前端 **450 passed，28 个测试文件**；本轮增加 **10** 个前端回归用例。
- Python ruff、前端 ESLint、vue-tsc、Vite 生产构建、git diff --check 均通过。
- 指定 cli/core/platforms/web 的 pytest-cov 总覆盖率 **91%**；OCR 模块仅 **23%**，不能据总体数字推断真实 OCR 已充分验证。
- uv pip check：安装的 57 个包兼容；npm ls --depth=0：无无效依赖；video 的 TypeScript 检查通过。
- video 的独立 lint 未通过，见 R17；保留该失败记录，没有伪称全仓库所有检查全绿。

复现命令：

~~~bash
.venv/bin/ruff check .
.venv/bin/python -m pytest -q --cov=cli --cov=core --cov=platforms --cov=web --cov-report=term
npm run lint
npm run typecheck
npm test
npm run build
uv pip check
npm ls --depth=0
(cd video && ./node_modules/.bin/tsc --noEmit)
(cd video && npm run lint)  # 已知 Grain.tsx 错误
git diff --check
~~~

测试中的网络、模型与第三方服务大多使用 mock/隔离 transport。早期定向测试发现继承本机环境凭证会尝试真实 LLM 请求，并收到 401；随后增加了自动凭证隔离，最终验证没有使用真实服务凭证。没有重新登录平台、下载完整 ASR 模型、构建 Docker 镜像或人工验收完整宣传片。Python 有一条既有 Starlette/httpx 弃用警告；前端测试有 jsdom 导航提示，Vite 保留运行时加载 fonts.css 的提示，均未因此屏蔽检查。
