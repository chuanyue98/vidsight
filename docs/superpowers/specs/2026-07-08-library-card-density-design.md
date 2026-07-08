# 内容库体验优化第二批：卡片摘要预览与标签设计

## 背景

"内容库体验优化"第一批（加载态/分页/全选，PR #42）已合并。本批是第二个子项目：给 `LibraryCard.vue` 加上摘要预览和标签，让用户扫一眼就知道这条记录大致讲了什么，不用点进去。

调研 `web/library.py` 后发现成本比预期低很多：

- `keywords`（标签）其实已经在列表接口的返回里了——`_row_to_item` 早就从 `summary` JSON 里解析出 `keywords` 返回给前端，只是 `LibraryCard.vue` 没渲染它。
- `summary` 原始 JSON 已经被查出来（在 `_LIST_SELECT_COLS` 里），多解析一个 `overview` 字段零额外查询成本。
- 用户在需求讨论中明确只要"摘要预览"和"标签"两项，不要同步状态徽章（虽然 `sync_status`/`sync_platforms`/`sync_error` 三个字段也已存在于表中，加进列表接口同样便宜，但本批不做——留给以后如果有需要再单独提）。

## 范围

**In scope：**
- 后端：`_row_to_item` 返回值里加 `overview` 字段
- 前端：`LibraryCard.vue` 渲染摘要预览行（单行省略号截断）+ 标签行（最多 3 个，复用 `.vs-tag-inline` 样式）
- `style.css` 新增少量规则（摘要行截断样式、标签行紧凑间距）——与上一批"不碰 CSS"不同，这批需要新的视觉元素，属于本批设计里的有意选择

**Out of scope：**
- 同步状态徽章（用户明确排除，且相关字段目前也没有必要占用列表查询的额外栏位）
- 首页 `HomeScreen.vue` 的"最近解析"卡片（那是独立的、不用 `LibraryCard.vue` 的卡片实现，不在本批范围）
- 修改 `keywords`/`summary` 的生成逻辑（AI 摘要生成本身不变，只是把已有数据多展示一点）

## 架构

### 后端改动

`web/library.py` 的 `_row_to_item` 函数（第 429-448 行附近），在已有的 `"keywords": summary_data.get("keywords") or [],` 之后加一行：

```python
"overview": (summary_data.get("overview") or "").strip(),
```

`_LIST_SELECT_COLS` 不变（`summary` 列已经在查询里）。FTS 路径（`_list_analyses_fts`）复用同一个 `_row_to_item`，自动获得这个字段，不用单独改。

`tests/test_library_search.py` 里的 `test_item_shape_unchanged` 是一个锁定返回字段形状的测试，需要同步把 `"overview"` 加进期望的 key 集合里。

### 前端改动

`frontend/src/components/LibraryCard.vue`：

```js
const overview = computed(() => props.item.overview || "");
const tags = computed(() => (props.item.keywords || []).slice(0, 3));
```

模板在标题行和日期行之间插入两行（都用 `v-if` 控制，没数据就不占地方）：

```html
<div class="rt">{{ displayTitle(item) }}</div>
<div v-if="overview" class="rp">{{ overview }}</div>
<div v-if="tags.length" class="rk">
  <span v-for="k in tags" :key="k" class="vs-tag-inline sm"><span class="hash">#</span>{{ k }}</span>
</div>
<div class="rm">{{ formatDate(item.created_at) }} · {{ sourceLabel }} · @{{ ownerLabel }}</div>
```

`frontend/src/style.css` 新增（紧邻现有的 `.vs-recent-grid .lib-card .rm` 规则之后）：

```css
.vs-recent-grid .lib-card .rp {
    font-size: 11px;
    color: var(--fg-subtle);
    line-height: 1.4;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.vs-recent-grid .lib-card .rk {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
}
.vs-recent-grid .lib-card .vs-tag-inline.sm {
    padding: 1px 6px;
    font-size: 10px;
}
```

## 数据流

`listAnalyses()` 的响应现在每个 item 多带一个 `overview: string` 字段（`keywords` 已经有了）。`LibraryPanel.vue` 不用改——它只是把 `items` 数组原样传给 `LibraryCard`，`LibraryCard` 自己从 `props.item` 里读 `overview`/`keywords`。没有新的网络请求，没有新的 loading 态。

## 错误处理

- `overview` 为空字符串或 `keywords` 为空数组：对应的行整体不渲染（`v-if`），不显示"暂无摘要"之类的占位文案——卡片本来就有标题和日期兜底，多一行空占位没有意义。
- 旧记录（在这个字段加入之前生成的 `summary` JSON 里没有 `overview` 键）：`summary_data.get("overview") or ""` 会兜底成空字符串，和"没有摘要"走同一个不渲染分支，不会报错。

## 测试计划

**后端**（`tests/test_library_search.py`）：
1. `test_item_shape_unchanged` 追加 `overview` 到期望的 key 集合，并对插入数据的 `summary` 加上 `overview` 字段，断言返回值里 `item["overview"]` 等于预期文本
2. 新增一个用例：`summary` JSON 里没有 `overview` 键时，返回的 `item["overview"]` 是空字符串而不是报错或 `None`

**前端**（`frontend/src/components/__tests__/LibraryCard.spec.js`）：
1. `item.overview` 有内容时渲染 `.rp` 行，文本正确
2. `item.overview` 为空/缺失时 `.rp` 不渲染
3. `item.keywords` 有 5 个标签时只渲染前 3 个
4. `item.keywords` 为空/缺失时 `.rk` 不渲染
