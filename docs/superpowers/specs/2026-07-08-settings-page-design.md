# 设置页设计：从弹窗升级为独立屏幕

日期：2026-07-08
状态：已批准（对话中确认布局与分组）

## 背景与动机

当前设置入口是 `SettingsModal.vue`（约 150 行），一个弹窗里塞了约 16 个字段、横跨 5 个互不相干的领域，全靠一条长滚动串起来。已知还会继续增长：README 明确列出 3 个"暂未在设置页暴露"的总结参数（`custom_prompt`、`key_point_count`、`show_emoji`），后端 `AnalyzeRequest` 已支持。

决定：升级为独立 `/settings` 屏幕，复用现有 `activeScreen` 多屏模式；同时把 3 个总结参数补进 UI 并打通数据流；`SettingsModal` 退役删除。

## 布局（用户已选定：左侧锚点导航）

```
┌───────────────────────┐
│ ⚙ 系统设置            │
├───────┬───────────────┤
│模型服务│ ┌─模型服务─┐   │
│转写ASR│ │ [......] │   │
│总结偏好│ └──────────┘   │
│Cookie │ ┌─转写ASR──┐   │
│笔记同步│ │ [......] │   │
│       │ └──────────┘   │
│       │   [保存配置]    │
└───────┴───────────────┘
```

- 左列 sticky 锚点导航；点击锚点 `scrollIntoView` 并高亮该项
- 滚动联动高亮用 IntersectionObserver 实现；运行环境无该 API（如 jsdom 测试）时静默跳过，属纯增强
- 窄屏（媒体查询）时锚点列折叠到内容区顶部横排
- 内容区底部 sticky 保存栏

## 分组与字段

| 分组（锚点） | 字段 |
| --- | --- |
| 模型服务 | `api_base`、`api_key`、`model`、`temperature` |
| 转写（ASR） | `allow_asr`、`asr_model`、`asr_language` |
| 总结偏好 | `use_llm`、`key_point_count`（数字，0=模型自选 5-10 条）、`show_emoji`、`custom_prompt`（textarea） |
| 平台 Cookie | `zhihu_cookies`（monospace textarea） |
| 归档与笔记同步 | `allow_archive`、`notion_api_key`、`notion_parent_id`、`obsidian_vault_path`、`feishu_app_id`、`feishu_app_secret`、`feishu_folder_token`、`sync_on_complete` |

新增 3 个字段的 localStorage 持久化：`custom_prompt` 为字符串；`key_point_count` 存字符串、读取时 `parseInt` 非法回落 `0`；`show_emoji` 与其他默认为 false 的开关同规则（`=== "true"`）。

## 组件与数据流

### 路由与屏幕接入
- `frontend/src/router.js`：新增 `{ path: '/settings', name: 'settings' }`，空渲染组件，模式同现有路由
- `frontend/src/App.vue`：
  - 侧边栏设置按钮 `@click` 由 `settingsOpen = true` 改为 `showScreen('settings')`；active 高亮条件改为 `activeScreen === 'settings'`
  - 新增 `<section id="screen-settings" class="vs-screen" v-show="activeScreen === 'settings'">` 挂载 `SettingsPanel`
  - 删除 `SettingsModal` 的 import、挂载点与 `settingsOpen` 状态

### SettingsPanel.vue（新组件）
- Props：`active: Boolean`（父组件传 `activeScreen === 'settings'`）
- `active` 由 false → true 时从 localStorage 重新加载全部字段（保留弹窗"每次打开重读"语义）；`immediate: true` 覆盖首次挂载即激活的情况
- 保存：逐 key 写 localStorage（布尔转字符串，与现逻辑一致）+ `notify("配置已保存", "success")`；保存后停留在设置页
- 表单默认值/开关读取规则沿用 `SettingsModal` 现有的 `FIELD_DEFAULTS` / `CHECKBOX_KEYS` / `DEFAULT_FALSE_CHECKBOXES` 结构，扩展 3 个新 key

### api.js（让新字段生效）
- `DEFAULT_CONFIG` 与 `getAnalysisConfig()` 增加 `custom_prompt`（`""`）、`key_point_count`（`0`，parseInt 非法回落 0）、`show_emoji`（`false`）
- URL 解析：`createAnalyzePayload` 为 spread，自动携带；后端 `AnalyzeRequest` 已有这三个字段，零改动
- 本地上传：`createLocalAnalysisFormData` 追加 3 个字段

### 后端小改（本地上传一致性）
- `web/app.py` 的 `analyze_local` 增加 `custom_prompt: str = Form("")`、`key_point_count: int = Form(0)`、`show_emoji: bool = Form(False)`，传入其构造的 `AnalyzeRequest`

## 错误处理

- localStorage 读写为同步操作，无实际失败路径；`key_point_count` 非法输入在读取侧兜底为 0
- IntersectionObserver 缺失时跳过滚动联动，点击锚点导航不受影响

## 测试

- 新增 `frontend/src/components/__tests__/SettingsPanel.spec.js`：
  - 迁移原 modal 测试语义：开关默认值、localStorage 读取、`active` 重新激活时 reload、保存写回全部 key + notify
  - 新字段：三个总结参数的默认值、保存、`key_point_count` 输入
  - 锚点导航：点击锚点高亮切换（scrollIntoView 打桩）
- 删除 `SettingsModal.vue` 与 `SettingsModal.spec.js`
- 更新 `frontend/src/__tests__/App.spec.js`：设置按钮触发切屏而非弹窗
- 更新 `frontend/src/__tests__/router.spec.js`：`/settings` 路由存在且同步 `activeScreen`
- 后端：`analyze_local` 新 Form 参数进入 config 的测试
- 新增 `frontend/src/lib/__tests__/api.spec.js`（目前 `api.js` 无专属测试）：`getAnalysisConfig` 三个新字段的默认值、localStorage 读取、`key_point_count` parseInt 非法回落 0，以及 `createLocalAnalysisFormData` 追加三字段

## 收尾

- `npm run build` 重建 `web/static/` 并随源码一并提交（CI 强制）
- README「配置」一节更新：删除"暂未在设置页暴露"的说明，改为描述设置页分组
