# Provider 管理功能设计

## 目标

在模型服务设置中支持保存多组 provider 配置（名称、api_base、api_key、model），并可切换使用。

## 存储方案

纯前端 localStorage，无需服务端改动。

### localStorage Key

| Key | 类型 | 说明 |
|---|---|---|
| `vidsight_providers` | `Provider[]` JSON | 所有已保存的 provider 列表 |
| `vidsight_active_provider` | `string` | 当前选中的 provider id |

### Provider 结构

```typescript
interface Provider {
  id: string          // 短 ID，如 "prov_xxxxx"
  name: string        // 用户自定义名称，如 "DeepSeek"
  api_base: string    // API 端点
  api_key: string     // API 密钥
  model: string       // 模型名称
  temperature: number // 温度 (0-2)
}
```

## 改动文件

### frontend/src/lib/api.js

新增函数：
- `getProviders()` — 读 `vidsight_providers`，无数据返回 `[]`
- `getActiveProvider()` — 读 `vidsight_active_provider`，无数据返回 `null`
- `setActiveProvider(id)` — 写 `vidsight_active_provider`
- `saveProvider(provider)` — 有 id 则更新，无 id 则生成新 id 后追加
- `deleteProvider(id)` — 从数组移除

改动函数：
- `getAnalysisConfig()` — 改为从 active provider 读取字段

迁移逻辑（在 `getProviders()` 或模块初始化时执行一次）：
- 如果 `vidsight_providers` 不存在且旧的 `api_base` 有值：
  - 创建一个名为"默认"的 provider，值从旧 key 读取
  - 清除旧 key（`api_base`、`api_key`、`model`、`temperature`）

### frontend/src/components/SettingsPanel.vue

在设置面板顶部新增 provider 管理区域：

1. **Provider 选择器** — `<select>` 下拉框，列出所有 provider 名称
2. **添加按钮** — "新增"按钮，弹窗 prompt 输入名称后创建
3. **保存按钮** — 将当前字段值保存到当前 provider
4. **删除按钮** — 确认后移除当前 provider，切换到第一个

交互逻辑：
- 切换下拉 → 字段自动填充该 provider 的值
- 修改字段后需手动点"保存"（避免无意覆盖）
- 添加 → 用默认值创建新 provider，自动切换到它
- 删除最后一个时显示提示"至少保留一个 provider"
- 删除后自动切换到数组第一个

### 前端构建

npm run build → web/static/

## 未改动

- 后端（FastAPI）：完全不需要改
- 其他前端组件（ProcessingPanel、ChatDrawer 等）：它们已通过 `getAnalysisConfig()` 读取配置，自动生效
- 原先的 `.env` 环境变量 `DEEPSEEK_API_KEY`：仍作为服务端兜底（当 `api_key` 为空时）

## 向后兼容

首次打开新版自动迁移旧配置到新系统，用户无感。

## 测试计划

- `api.js` 新增函数的单元测试（getProviders / saveProvider / setActiveProvider / deleteProvider）
- SettingsPanel 测试：验证 provider 切换、保存、删除、添加流程
- 验证迁移逻辑：旧 key 存在时正确创建默认 provider
