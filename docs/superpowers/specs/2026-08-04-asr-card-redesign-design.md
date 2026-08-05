# 转写 (ASR) 卡片重设计

日期:2026-08-04
状态:已批准(用户逐节确认)

## 背景与目标

SettingsPanel 的「转写 (ASR)」卡片(`#sec-asr`)与模型库(`#sec-models`)脱节:模型下拉只列裸名字(tiny/base…),不显示安装状态、大小,也不能从这里安装。用户要求重新设计,**同时**解决:

1. **模型与安装状态联动** —— 模型下拉反映已安装/未安装/安装中 + 大小,没装的可直接下载。
2. **视觉/信息架构更清晰** —— 本地/云端分组、字段排布、文案重做。

用户已确认的关键决策:
- 卡片整体分「本地 / 云端」两大块,互斥显示。
- 模型选择用**原生下拉 + 选中项状态行**(不做自绘商店式列表)。
- 独立的「模型管理」卡片 **保留**,两者共存、共享同一份 `storeModels` 数据,状态自动同步。

## 非目标 (Out of Scope)

- 后端零改动(不碰 `web/app.py`、`web/schemas.py`、`core/models_store.py`、`core/asr.py`)。
- 不迁移用户已存于 localStorage 的设置值(`form.asr_backend`/`form.asr_model` 语义不变)。
- 不改「模型管理」卡片本身(仅保留原样)。
- 不动 Whisper 的 device/compute 配置(仍是服务端 `VIDSIGHT_ASR_DEVICE` 等环境变量)。

## 当前实现(改动基线)

`frontend/src/components/SettingsPanel.vue`:

- `ASR_BACKENDS`(≈line 97):`faster-whisper` → `[tiny, base, small, medium, large, large-v3-turbo]`;`funasr` → `[paraformer-zh, SenseVoiceSmall]`。
- `ASR_BACKEND_DEFAULTS`(≈line 112):faster-whisper=`base`,funasr=`paraformer-zh`,cloud=`whisper-1`。
- `KNOWN_LOCAL_ASR_MODELS`(≈line 118):所有本地模型的 value 集合。
- `MODEL_STATUS_LABELS`(≈line 122)、`storeModels`/`storeTotalBytes`/`storeDir`(≈line 131)、`storePollTimer`、`fetchStoreModels`、`startStorePolling`/`stopStorePolling`、`modelStatusColor`、`fmtBytes`。
- `#sec-asr` 模板(≈line 699–825):`allow_asr` 开关 → 「ASR 后端」下拉 + 「ASR 模型」下拉 → 「ASR 语言」 → 云端专属 API Base/Key。
- `watch(() => form.asr_backend, …)`(≈line 201):切换 backend 时重置/校验 `asr_model` 是否在允许集合(见下「兼容性细节」)。
- `#sec-models` 模板(≈line 828 起):模型库管理卡片,保持原样。

## 新设计

### S1 · 卡片整体结构(本地/云端两块)

- 保留顶部总开关 `allow_asr`「允许本地转写 (ASR)」。
- 删除「ASR 后端」下拉,改为两个**分段入口**:`本地转写` / `云端 ASR`。
- 选**本地**时显示本地配置区:
  - **引擎**分段(Whisper / funasr);
  - **模型**下拉(内容随引擎);
  - **语言**输入。
- 选**云端**时显示云端配置区:
  - API Base、API Key、模型(`whisper-1` 文本输入),字段与文案沿用现卡片,只做重排。
- `form.asr_backend` 取值保持 `faster-whisper` / `funasr` / `cloud`:
  - 本地转写选中且引擎=Whisper → `faster-whisper`;
  - 本地转写选中且引擎=funasr → `funasr`;
  - 云端选中 → `cloud`。

### S2 · 模型选择器联动模型库(原生下拉 + 选中项状态行)

**模型下拉** 沿用原生 `<select>`,选项 label 带状态标记(基于 `storeModels`):

- 例:`base · 已安装 (141 MB)`、`tiny · 未安装 (75 MB)`、`small · 未安装 (464 MB)`、`SenseVoiceSmall · 未安装 (897 MB)`。
- 大小展示:已安装 → `installed_bytes`;未安装 → `expected_bytes`。
- 安装中/已损坏/失败等非常态也可在 label 标注(如 `· 安装中 42%`、`· 已损坏`)。

**状态行** 位于下拉下方,仅针对当前选中模型:

- 状态徽标(颜色复用现有 `modelStatusColor`)+ 大小;
- 未安装 → 「安装」按钮:触发 `POST /api/models/install`(现有 `installStoreModel`),成功后再 `fetchStoreModels()` 刷新,轮询接管进度;
- 安装中 → 进度条 + `%`(复用 `m.progress`);
- 已安装 → 「删除」按钮(小号,`color: var(--err)`);
- 已损坏 / 安装失败 → 错误文案 + 「重新安装」按钮。

**数据来源**:直接读现有 `storeModels`(组件级 ref,全局轮询,两卡片自动同步,无需新增请求)。

**映射函数**:新增前端辅助 `storeModelIdFor(asr_backend, asr_model)` → 模型库 id,用于从 `storeModels` 中查找选中项:

- `faster-whisper` + `tiny|base|small|medium|large|large-v3-turbo` → `whisper-${value}`;
- `funasr` + `paraformer-zh` → `funasr-paraformer-zh`;
- `funasr` + `SenseVoiceSmall` → `funasr-sensevoice-small`;
- `cloud` → `null`(云端不查模型库)。

### 兼容性细节

- `form.asr_model` 值不变;后端 `resolve_whisper_model_id` / `resolve_funasr_model_id` 已能解析这些裸值,后端零改动。
- 现有 `watch(() => form.asr_backend, …)` 的行为(切到 cloud 时把模型置回默认、校验允许集合)需在新结构下保留等价逻辑:
  - 引擎分段切换(whisper ⇄ funasr)时,若当前 `asr_model` 不在新引擎允许集合,重置为该引擎默认值;
  - 切到云端时重置为 `whisper-1`;
  - 切回本地时恢复该引擎默认模型。
- 本地/云端的选中状态本身不持久化——每次进入面板依据 `form.asr_backend` 推导:非 `cloud` → 本地;`cloud` → 云端。

## 测试

`frontend/src/components/__tests__/SettingsPanel.spec.js`(模型管理 describe 不动,新增 ASR 相关用例):

1. 分段切换:选「云端 ASR」后本地字段(引擎/模型/语言)隐藏、云端字段(API Base/Key)出现;选「本地转写」则相反。
2. 模型下拉选项 label 带状态标记(已安装/未安装 + 大小)。
3. 选中已安装模型 → 状态行显示「已安装」+ 大小 + 「删除」按钮;点击「删除」调用 `removeStoreModel`。
4. 选中未安装模型 → 显示「安装」按钮;点击调用 `installStoreModel` 并刷新列表。
5. 安装中 → 显示进度条百分比。
6. 已损坏 → 显示错误文案 + 重新安装入口。

回归:全量 `npm test`(含锚点 7 个、模型管理 describe 现有用例)必须全绿;`npx eslint frontend/src` 不引入新错误。

## 交付物

- 仅改 `frontend/src/components/SettingsPanel.vue` 与 `frontend/src/components/__tests__/SettingsPanel.spec.js` 两个文件。
- 提交信息形如:`feat(settings): redesign ASR card with model-store integration`。
