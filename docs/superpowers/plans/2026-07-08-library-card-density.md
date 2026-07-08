# Library Card Density (Summary Preview + Tags) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 `LibraryCard.vue` 加上摘要预览（`overview` 第一句）和标签（最多 3 个），让用户不用点进记录就能大致知道内容——这是"内容库体验优化"的第二批。

**Architecture:** 后端 `web/library.py` 的 `_row_to_item` 已经在解析 `summary` JSON 拿 `keywords` 了，多加一行解析 `overview` 字段零额外查询成本（`summary` 列早就在 `_LIST_SELECT_COLS` 里）。前端只改 `LibraryCard.vue`：两个新 computed + 两行新模板，都用 `v-if` 控制，没数据就不占地方。`style.css` 加三条新规则（本批与上一批不同，明确允许碰 CSS）。

**Tech Stack:** Python + pytest（后端）、Vue 3 `<script setup>` + Vitest（前端，均已有）。

**Spec:** `docs/superpowers/specs/2026-07-08-library-card-density-design.md`

## Global Constraints

- `overview` 缺失或为空 → 前端不渲染摘要行；`keywords` 为空 → 不渲染标签行。不显示"暂无摘要"占位文案。
- 标签最多显示 3 个（`keywords.slice(0, 3)`）。
- 摘要预览用 CSS 单行省略号截断（`white-space:nowrap; overflow:hidden; text-overflow:ellipsis`），不用 JS 算字数。
- 标签复用已有的 `.vs-tag-inline` 样式（工作台已经在用），加一个 `sm` 修饰类调小尺寸，不新建标签组件。
- 不改 `_LIST_SELECT_COLS`、不改 `keywords`/`summary` 的生成逻辑、不改 `HomeScreen.vue`。
- 完成后前端 `npm run build` 重建 `web/static` 并提交（CI 强制校验）。
- 测试命令：前端 `npm run test`，后端 `./run_tests.sh`（或聚焦跑 `pytest tests/test_library_search.py -v`）。

---

### Task 1: 后端返回 `overview` 字段

**Files:**
- Modify: `web/library.py`（`_row_to_item` 函数，约第 429-448 行）
- Test: `tests/test_library_search.py`

**Interfaces:**
- Produces：`list_analyses()` 返回的每个 item 字典新增 `"overview": str` 键（缺失时为 `""`）。`keywords` 字段不变。

- [ ] **Step 1: 写失败测试**

打开 `tests/test_library_search.py`，把 `test_item_shape_unchanged` 函数：

```python
def test_item_shape_unchanged(db):
    _insert(
        db,
        id="shape",
        title="shape test title",
        owner="Owner",
        description="Desc",
        source_url="https://x.com/a/status/1",
        source="text",
        platform="twitter",
        media_url="https://x.com/a/status/1",
        images_json=json.dumps(["https://example.com/img.jpg"]),
        content_type="article",
        plain_text="shape test body",
        summary=json.dumps({"keywords": ["kw"]}),
    )

    item = library.list_analyses(db, q="shape test")["items"][0]
    assert set(item.keys()) == {
        "id", "title", "owner", "description", "pic", "duration",
        "source_url", "embed_url", "source", "platform", "media_url",
        "images", "content_type", "created_at", "keywords",
    }
    assert item["platform"] == "twitter"
    assert item["content_type"] == "article"
    assert item["images"] == ["https://example.com/img.jpg"]
    assert item["keywords"] == ["kw"]
```

改为：

```python
def test_item_shape_unchanged(db):
    _insert(
        db,
        id="shape",
        title="shape test title",
        owner="Owner",
        description="Desc",
        source_url="https://x.com/a/status/1",
        source="text",
        platform="twitter",
        media_url="https://x.com/a/status/1",
        images_json=json.dumps(["https://example.com/img.jpg"]),
        content_type="article",
        plain_text="shape test body",
        summary=json.dumps({"keywords": ["kw"], "overview": "Shape test overview."}),
    )

    item = library.list_analyses(db, q="shape test")["items"][0]
    assert set(item.keys()) == {
        "id", "title", "owner", "description", "pic", "duration",
        "source_url", "embed_url", "source", "platform", "media_url",
        "images", "content_type", "created_at", "keywords", "overview",
    }
    assert item["platform"] == "twitter"
    assert item["content_type"] == "article"
    assert item["images"] == ["https://example.com/img.jpg"]
    assert item["keywords"] == ["kw"]
    assert item["overview"] == "Shape test overview."


def test_overview_defaults_to_empty_string_when_missing(db):
    _insert(
        db,
        id="no-overview",
        title="no overview here",
        source_url="https://x.com/a/status/2",
        source="text",
        summary=json.dumps({"keywords": ["kw"]}),
    )

    item = library.list_analyses(db, q="no overview here")["items"][0]
    assert item["overview"] == ""
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_library_search.py -v -k "shape_unchanged or overview_defaults"`
Expected: `test_item_shape_unchanged` FAIL（`item.keys()` 里没有 `"overview"`，且 `KeyError` 或断言失败）；`test_overview_defaults_to_empty_string_when_missing` FAIL（同理，`item["overview"]` 抛 `KeyError`）

- [ ] **Step 3: 改 `_row_to_item`**

打开 `web/library.py`，找到（约第 429 行开始）：

```python
def _row_to_item(r: sqlite3.Row) -> dict[str, Any]:
    summary_data = _loads_json(r["summary"], {})
    images_data = _loads_json(r["images_json"], [])
    platform = r["platform"] or infer_platform(r["source_url"], r["source"])
    return {
        "id": r["id"],
        "title": r["title"],
        "owner": r["owner"],
        "description": r["description"],
        "pic": r["pic"],
        "duration": r["duration"],
        "source_url": r["source_url"],
        "embed_url": r["embed_url"],
        "source": r["source"],
        "platform": platform,
        "media_url": r["media_url"],
        "images": images_data,
        "content_type": r["content_type"] or "video",
        "created_at": r["created_at"],
        "keywords": summary_data.get("keywords") or [],
    }
```

改为：

```python
def _row_to_item(r: sqlite3.Row) -> dict[str, Any]:
    summary_data = _loads_json(r["summary"], {})
    images_data = _loads_json(r["images_json"], [])
    platform = r["platform"] or infer_platform(r["source_url"], r["source"])
    return {
        "id": r["id"],
        "title": r["title"],
        "owner": r["owner"],
        "description": r["description"],
        "pic": r["pic"],
        "duration": r["duration"],
        "source_url": r["source_url"],
        "embed_url": r["embed_url"],
        "source": r["source"],
        "platform": platform,
        "media_url": r["media_url"],
        "images": images_data,
        "content_type": r["content_type"] or "video",
        "created_at": r["created_at"],
        "keywords": summary_data.get("keywords") or [],
        "overview": (summary_data.get("overview") or "").strip(),
    }
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_library_search.py -v`
Expected: 全部 PASS（含新增的 1 个用例）

- [ ] **Step 5: 跑后端全量测试确认没有波及别处**

Run: `./run_tests.sh`
Expected: 174 passed（173 原有 + 1 新增）

- [ ] **Step 6: Commit**

```bash
git add web/library.py tests/test_library_search.py
git commit -m "feat: return overview field from list_analyses for library card previews"
```

---

### Task 2: 前端卡片渲染摘要预览与标签

**Files:**
- Modify: `frontend/src/components/LibraryCard.vue`
- Modify: `frontend/src/style.css`
- Test: `frontend/src/components/__tests__/LibraryCard.spec.js`

**Interfaces:**
- Consumes: Task 1 新增的 `item.overview: string`（已有的 `item.keywords: string[]` 不变）。
- Produces: 无新导出，`LibraryCard.vue` 内部渲染细节。

- [ ] **Step 1: 写失败测试**

打开 `frontend/src/components/__tests__/LibraryCard.spec.js`，在最后一个 `it(...)`（`"export button opens export URL and does not emit open"`）之后、`});`（`describe` 结尾）之前，追加：

```js
  it("renders overview preview when present", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, overview: "这是一段摘要预览文字" } },
    });
    expect(wrapper.find(".rp").exists()).toBe(true);
    expect(wrapper.find(".rp").text()).toBe("这是一段摘要预览文字");
  });

  it("does not render the overview row when overview is empty/missing", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rp").exists()).toBe(false);
  });

  it("renders at most 3 tags even when keywords has more", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, keywords: ["a", "b", "c", "d", "e"] } },
    });
    const chips = wrapper.findAll(".rk .vs-tag-inline");
    expect(chips).toHaveLength(3);
    expect(chips.map((c) => c.text())).toEqual(["#a", "#b", "#c"]);
  });

  it("does not render the tags row when keywords is empty/missing", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rk").exists()).toBe(false);
  });
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/LibraryCard.spec.js`（从 `frontend/` 目录）
Expected: 新增 4 个用例 FAIL（`.rp`/`.rk` 目前都不存在）

- [ ] **Step 3: 改 `LibraryCard.vue` 的 `<script setup>`**

把：

```js
const imageUrl = computed(() => firstImage(props.item));
const sourceLabel = computed(() => platformLabel(props.item));
const ownerLabel = computed(() => props.item.owner || platformLabel(props.item));
const pillLabel = computed(() =>
  isDocumentItem(props.item) ? contentTypeLabel(props.item) : formatDuration(props.item.duration),
);
```

改为：

```js
const imageUrl = computed(() => firstImage(props.item));
const sourceLabel = computed(() => platformLabel(props.item));
const ownerLabel = computed(() => props.item.owner || platformLabel(props.item));
const pillLabel = computed(() =>
  isDocumentItem(props.item) ? contentTypeLabel(props.item) : formatDuration(props.item.duration),
);
const overview = computed(() => props.item.overview || "");
const tags = computed(() => (props.item.keywords || []).slice(0, 3));
```

- [ ] **Step 4: 改模板**

把：

```html
    <div class="rt">{{ displayTitle(item) }}</div>
    <div class="rm">{{ formatDate(item.created_at) }} · {{ sourceLabel }} · @{{ ownerLabel }}</div>
```

改为：

```html
    <div class="rt">{{ displayTitle(item) }}</div>
    <div v-if="overview" class="rp">{{ overview }}</div>
    <div v-if="tags.length" class="rk">
      <span v-for="k in tags" :key="k" class="vs-tag-inline sm"><span class="hash">#</span>{{ k }}</span>
    </div>
    <div class="rm">{{ formatDate(item.created_at) }} · {{ sourceLabel }} · @{{ ownerLabel }}</div>
```

- [ ] **Step 5: 加 CSS**

打开 `frontend/src/style.css`，找到：

```css
.vs-recent-grid .lib-card .rm {
    line-height: 1.4;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
```

在它之后追加：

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

- [ ] **Step 6: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/LibraryCard.spec.js`
Expected: PASS（原有 6 个 + 新增 4 个 = 10 个）

- [ ] **Step 7: 跑前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 8: Commit**

```bash
git add frontend/src/components/LibraryCard.vue frontend/src/style.css frontend/src/components/__tests__/LibraryCard.spec.js
git commit -m "feat: render summary preview and tags on library cards"
```

---

### Task 3: 全量验证 + 构建产物

**Files:**
- Modify: `web/static/`（`npm run build` 产物）

- [ ] **Step 1: 后端全量测试**

Run: `./run_tests.sh`
Expected: 174 passed

- [ ] **Step 2: 前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 3: 重建构建产物**

Run: `npm run build`（从 `frontend/` 目录）
Expected: 构建成功

- [ ] **Step 4: 真实运行验证（superpowers:verification-before-completion）**

启动 `./serve`，用 Playwright 驱动真实服务器验证：
1. 打开内容库，若本地已有带摘要/标签的记录，确认卡片上出现摘要预览行和标签 chip；若摘要很长，确认单行省略号截断而不是撑高卡片
2. 若本地存在没有摘要/标签的旧记录，确认这些卡片不出现空白的摘要行或标签行（不占位）
3. 检查卡片布局在有/无摘要预览两种情况下都不错位（网格里高低不齐是可以接受的，CSS grid 允许行内单元格不同高）
4. 全程检查浏览器控制台无 `pageerror`/`console.error`

- [ ] **Step 5: Commit 构建产物**

```bash
git add web/static
git commit -m "build: rebuild frontend bundle for library card summary/tags"
```

## Self-Review Notes

- **Spec coverage**：spec 的三项（后端 `overview` 字段、前端摘要预览渲染、前端标签渲染）分别对应 Task 1 和 Task 2；CSS 新增在 Task 2 里一并完成。
- **Placeholder scan**：全文无 TBD；每一步都有可直接落盘的完整代码或精确的查找替换片段。
- **Type consistency**：`overview: str`（后端）与 `item.overview` / `computed(() => props.item.overview || "")`（前端）字段名和类型在 Task 1、Task 2 之间保持一致；`keywords`/`tags` 命名沿用现有约定（后端字段叫 `keywords`，前端 computed 变量叫 `tags` 是为了避免和已有的可能语义混淆——这是有意的命名选择，不是不一致）。
