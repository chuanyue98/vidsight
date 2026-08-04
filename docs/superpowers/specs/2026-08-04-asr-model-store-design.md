# ASR 模型统一管理(模型库 + 清单 + CLI/Web 管理)

日期:2026-08-04
状态:设计已确认

## 背景与问题

当前 ASR 有三个后端:`faster-whisper`(默认)、`funasr`(可选依赖组)、`cloud`(OpenAI 兼容 API)。本地两个后端的模型由框架在**运行时首次使用才下载**,落到各自的默认缓存:

- `faster-whisper` → huggingface_hub 默认缓存 `~/.cache/huggingface/hub`(`WhisperModel(model_id)` 传模型 ID 触发)
- `funasr` → modelscope 默认缓存 `~/.cache/modelscope/hub`(`AutoModel(model="iic/...")` 传模型 ID 触发)

`core/asr.py` 从未设置 `HF_HOME` / `MODELSCOPE_CACHE`,也没传本地路径,所以模型散落在框架各自的缓存目录里。问题:

- 用户不知道模型去哪找、怎么管、占多少磁盘
- 下载不可见(没有进度、没有明确报错),失败或很慢都发生在真正转写那一刻
- 模型版本不锁定,下载不确定、无法离线复用
- 三个后端三套模型命名空间和环境,混乱

## 目标

建立一个**项目自有的统一模型库**,由我们控制模型文件的获取、存放、版本、状态;转写时把本地路径交给框架,框架不再自己上网或往缓存里乱放。同时提供统一清单、CLI、Web 设置页和可见的下载进度/报错。

- 本地两个后端(`faster-whisper` 与 `funasr`)都保留、统一收编;`cloud` 后端保持现状(它是 API,不涉及模型目录)
- 设计范围是模型管理,不含后端抽象重构(统一调用层留作后续可选演进)

## 架构与组件

### 1. 模型库与统一清单

目录布局(默认项目下 `models/`,可被 `VIDSIGHT_MODELS_DIR` 环境变量覆盖):

```
models/
├── manifest.json               # 统一清单,提交进仓库(.gitignore 豁免)
├── whisper-tiny/
├── whisper-base/
├── whisper-small/
├── whisper-medium/
├── whisper-large-v3-turbo/
├── funasr-paraformer-zh/
├── funasr-sensevoice-small/
├── funasr-paraformer-zh-spk/
└── funasr/_cache/              # funasr 的 VAD/punc/spk 子模型统一落这(ModelScope cache)
```

`manifest.json` 描述"怎么拿到这个模型",不含运行时状态:

```json
{
  "whisper-base": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-base",
    "revision": "<锁定 revision>",
    "size_bytes": 151000000
  }
}
```

清单覆盖模型(实现时解析并锁死各模型 revision):

| 清单 id | backend | source |
|---|---|---|
| `whisper-tiny` / `whisper-base` / `whisper-small` / `whisper-medium` / `whisper-large-v3-turbo` | faster-whisper | `Systran/faster-whisper-<size>` |
| `funasr-paraformer-zh` | funasr | `iic/paraformer-zh` |
| `funasr-sensevoice-small` | funasr | `iic/SenseVoiceSmall` |
| `funasr-paraformer-zh-spk` | funasr | `iic/paraformer-zh-spk` |

状态(**已装/未装/损坏/版本不符/安装中**)由 `core/models_store.list_installed()` 运行时扫描目录得出,**不写回 manifest**。

`.gitignore`:`models/` 整体忽略,`!models/manifest.json` 豁免。

### 2. `core/models_store.py`(模型库唯一管理者)

其他代码不直接碰模型磁盘,只通过这里。

- `models_dir() -> Path`:`VIDSIGHT_MODELS_DIR` 或项目 `models/`
- `load_manifest() -> dict`:加载 `manifest.json`
- `ensure(model_id, progress_cb=None) -> Path`:保证本地有该模型并返回本地路径
  - 已装且校验通过 → 直接返回
  - 未装 → 下载(`huggingface_hub.snapshot_download(... local_dir=models/<id>, revision=锁定)`;funasr 用 `modelscope.snapshot_download(... local_dir=...)`),回调字节进度
  - 下载完成校验大小,与 `size_bytes` 相差过大 → 标记损坏
- `list_installed() -> list[dict]`:每个模型的状态、已装大小、磁盘占用合计
- `install(model_id, progress_cb=None) -> Path`:确保已装,失败抛带可执行下一步的 `VideoSummaryError`
- `remove(model_id) -> None`:删除目录
- 并发保护:同进程内存锁 + `models/.lock` 文件锁,避免两个进程同时下载同一模型
- 下载中断残留:由 `verify` 识别,`install` 重下(`snapshot_download` 支持断点续传)

### 3. 转写接入

只改"模型文件从哪来",后端选择与按时长选模型逻辑(`select_asr_model` / `normalize_backend`)保持不变。

- `core/asr.py:get_whisper_model`:`WhisperModel(str(models_store.ensure(model_id)))` —— 传本地路径,不再触发网络下载
- `core/asr.py` funasr worker:子进程 `Popen(env=...)` 里设 `MODELSCOPE_CACHE=<models_dir>/funasr/_cache`,worker 内 `AutoModel(model=str(models_store.ensure(funasr 模型 id)))`;VAD/punc/spk 子模型(`fsmn-vad` / `ct-punc` / `cam++`)随 `MODELSCOPE_CACHE` 统一落进 store

### 4. 管理入口

**CLI**(`vidsight` 增加 `models` 子命令组):

- `vidsight models list` —— id / backend / 状态 / 已装大小 / 合计
- `vidsight models install <id...>`(支持 `--all`)—— 实时字节进度
- `vidsight models remove <id>`
- `vidsight models verify` —— 对照清单校验完整性

**Web 设置页**(SettingsPanel 新增"模型管理"区块):

- 列出清单所有模型:状态徽标、已装大小、安装/删除按钮
- 后端接口:
  - `GET /api/models` → 清单 + 每个模型实时状态
  - `POST /api/models/install` `{model_id}` → 后台线程下载、立即返回;前端轮询 `GET /api/models`,状态 `installing(进度%)` → `installed`
  - `POST /api/models/remove` `{model_id}`
- POST 写接口照常过 CSRF 中间件(同源,无影响)

**下载进度/报错可见性**:

- CLI 安装:字节进度打印
- 设置页安装:轮询进度
- 解析任务命中"模型未装":自动触发下载,进度走现有 SSE(`msg` / `asr_progress` 通道);失败给明确报错

### 5. 错误处理

- 下载失败(断网/磁盘满/大小不符/取消)→ 统一 `VideoSummaryError`,带可执行的下一步(装哪个模型、命令是什么)
- 离线且没装 → `缺模型 <id>:运行 vidsight models install <id>,或在设置页安装`
- 下载中断残留 → `verify` 识别,`install` 重下

### 6. 迁移

`vidsight models install` 默认尝试**从现有框架缓存收养**:检查 `~/.cache/huggingface/hub/models--Systran--faster-whisper-<size>/snapshots/<rev>` 等,revision 匹配就直接拷贝进 store(省去重新下载几个 GB);无缓存才真正下载。收养后不删除旧缓存目录,避免影响其他工具。

### 7. 测试

- `core/models_store.py`:manifest 加载、`ensure`(mock 下载器)、状态计算(已装/损坏/版本不符)、`remove`、并发锁
- CLI:`models list/install/remove/verify` 命令(tmpdir + 假下载器)
- API:`GET/POST /api/models` 三个接口(FastAPI TestClient)
- 前端:SettingsPanel 模型区块 + `api.js` 封装(vitest)
- 现有 ASR 测试保持通过(已 mock `WhisperModel` / funasr worker,只验证接入点传参变成本地路径)

## 明确不做(本期范围外)

- 统一后端调用层抽象(方案 C):后续如需再加,不影响模型库价值
- 删除旧的 HF/ModelScope 缓存目录(收养后保留,避免影响其他工具)
- cloud 后端模型管理(它是远程 API)
