# Model Service: Auto-Discover Available Models Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the user fetch the list of models available for whatever LLM API base/key is currently typed into Settings, surfaced as autocomplete suggestions on the existing model-name field — no presets, no change to how the field is saved.

**Architecture:** A new backend helper (`list_openai_models`) mirrors the existing `openai_chat_completion`/`normalize_api_base` pattern in `web/summarization.py`, calling `GET {base}/models` instead of `POST {base}/chat/completions`. A new `POST /api/models/list` endpoint exposes it, following the exact `effective_api_key()` / `VideoSummaryError` conventions already used by the `/proofread` and `/analyze` endpoints. The frontend adds a thin `api.js` wrapper and a button + `<datalist>` in `SettingsPanel.vue`'s existing "模型服务" card.

**Tech Stack:** FastAPI + pydantic (backend), Vue 3 `<script setup>` (frontend), pytest + httpx.AsyncClient (backend tests), Vitest + @vue/test-utils (frontend tests).

## Global Constraints

- This work lands on the **already-open** branch `feat/chat-markdown-and-busy-state` (PR #53) — no new branch, no new worktree. Work directly in `/home/cy/github/chuanyue98/vidsight/.worktrees/chat-markdown-and-busy-state` (already set up and on that branch).
- Push new commits to `origin feat/chat-markdown-and-busy-state` when done — they'll appear in the existing PR #53, no new `gh pr create` needed.
- Frontend build output (`web/static/`) is a committed Vite artifact — run `npm run build` once at the end, not per-task.
- Run `npm test` (frontend) and `uv run pytest tests/test_api.py` (backend) after each task; all existing tests must keep passing.
- No new npm/pip dependencies.
- No preset provider list — this is deliberately out of scope per the approved spec (`docs/superpowers/specs/2026-07-09-model-service-auto-discovery-design.md`).

---

### Task 1: Backend — `list_openai_models` helper + `/api/models/list` endpoint

**Files:**
- Modify: `web/summarization.py` (add `list_openai_models`, after `openai_chat_completion` which ends around line 130)
- Modify: `web/schemas.py` (add `ModelListRequest`, alongside `AskRequest`/`RewriteRequest`/`ProofreadRequest`)
- Modify: `web/app.py` (add the endpoint; add `ModelListRequest` to the existing `from web.schemas import (...)` block at line 38-49; add `list_openai_models` to the existing `from web.summarization import (...)` block at line 68-74)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: existing `normalize_api_base(api_base: str) -> str` and `VideoSummaryError` (already imported in `web/summarization.py`).
- Produces: `list_openai_models(api_base: str, api_key: str, timeout: float = 15.0) -> list[str]` (sorted model ids); `ModelListRequest` pydantic model with `.effective_api_key()`; `POST /api/models/list` returning `{"models": [...]}`.

- [ ] **Step 1: Write the failing backend tests**

Add to `tests/test_api.py` (follow the file's existing `client`/`test_db` fixture pattern — see `test_proofread_subtitles_api` for the closest analog):
```python
@pytest.mark.anyio
async def test_list_models_api_success(client):
    with patch("web.app.list_openai_models", return_value=["deepseek-chat", "deepseek-reasoner"]) as mock_list:
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": "test-key"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"models": ["deepseek-chat", "deepseek-reasoner"]}
    mock_list.assert_called_once_with("https://api.deepseek.com/v1", "test-key")


@pytest.mark.anyio
async def test_list_models_api_missing_key(client):
    resp = await client.post(
        "/api/models/list",
        json={"api_base": "https://api.deepseek.com/v1", "api_key": ""},
    )
    assert resp.status_code == 400
    assert "API Key" in resp.json()["detail"]


@pytest.mark.anyio
async def test_list_models_api_upstream_error(client):
    from core import VideoSummaryError
    with patch("web.app.list_openai_models", side_effect=VideoSummaryError("获取模型列表失败: HTTP 401")):
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": "bad-key"},
        )
    assert resp.status_code == 400
    assert "HTTP 401" in resp.json()["detail"]
```

Also add to `tests/test_summarization.py` (check the top of that file for how `urllib.request.urlopen` is mocked for `openai_chat_completion` — mirror that exact pattern):
```python
def test_list_openai_models_returns_sorted_ids(monkeypatch):
    from web.summarization import list_openai_models

    class FakeResponse:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    body = json.dumps({"data": [{"id": "deepseek-reasoner"}, {"id": "deepseek-chat"}]}).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeResponse(body))

    result = list_openai_models("https://api.deepseek.com/v1", "test-key")
    assert result == ["deepseek-chat", "deepseek-reasoner"]


def test_list_openai_models_raises_on_malformed_response(monkeypatch):
    from web.summarization import list_openai_models
    from core import VideoSummaryError

    class FakeResponse:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    body = json.dumps({"unexpected": "shape"}).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeResponse(body))

    with pytest.raises(VideoSummaryError, match="无法解析"):
        list_openai_models("https://api.deepseek.com/v1", "test-key")


def test_list_openai_models_raises_on_http_error(monkeypatch):
    from web.summarization import list_openai_models
    from core import VideoSummaryError
    import urllib.error

    def raise_http_error(req, timeout=None):
        raise urllib.error.HTTPError("url", 401, "Unauthorized", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", raise_http_error)

    with pytest.raises(VideoSummaryError, match="HTTP 401"):
        list_openai_models("https://api.deepseek.com/v1", "bad-key")
```
(If `json` isn't already imported at the top of `tests/test_summarization.py`, add `import json`.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_api.py -k list_models -v` and `uv run pytest tests/test_summarization.py -k list_openai_models -v`
Expected: FAIL — `list_openai_models`/`ModelListRequest`/the endpoint don't exist yet.

- [ ] **Step 3: Add `list_openai_models` to web/summarization.py**

Insert after `openai_chat_completion` (which ends with the `raise VideoSummaryError("模型接口返回了无法解析的响应") from exc` line):
```python
def list_openai_models(api_base: str, api_key: str, timeout: float = 15.0) -> list[str]:
    url = f"{normalize_api_base(api_base)}/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            res = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"获取模型列表失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"获取模型列表失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VideoSummaryError("获取模型列表超时") from exc

    try:
        ids = [item["id"] for item in res["data"] if item.get("id")]
    except (KeyError, TypeError) as exc:
        raise VideoSummaryError("模型列表接口返回了无法解析的响应") from exc
    return sorted(ids)
```

- [ ] **Step 4: Add `ModelListRequest` to web/schemas.py**

Insert after `ProofreadRequest` (which ends with its `effective_api_key` method):
```python
class ModelListRequest(BaseModel):
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key)
```

- [ ] **Step 5: Add the endpoint to web/app.py**

Update the `from web.schemas import (...)` block (lines 38-49) to add `ModelListRequest`:
```python
from web.schemas import (
    AnalyzeRequest,
    AskRequest,
    DeleteRequest,
    DEFAULT_API_BASE,
    DEFAULT_ASR_LANGUAGE,
    DEFAULT_ASR_MODEL,
    DEFAULT_MODEL,
    SyncRequest,
    RewriteRequest,
    ProofreadRequest,
    ModelListRequest,
)
```
Update the `from web.summarization import (...)` block (lines 68-74) to add `list_openai_models`:
```python
from web.summarization import (
    answer_question,
    summarize_locally,
    summarize_with_llm,
    rewrite_summary,
    proofread_subtitles,
    list_openai_models,
)
```
Add the endpoint near `proofread_record_subtitles` (right after it, before `@app.post("/api/analyze")`):
```python
@app.post("/api/models/list")
async def list_models(request: ModelListRequest):
    if not request.effective_api_key():
        raise HTTPException(status_code=400, detail="请先在设置中配置 LLM API Key")
    try:
        models = await run_in_threadpool(
            list_openai_models, request.api_base, request.effective_api_key()
        )
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"models": models}
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_api.py -k list_models -v` and `uv run pytest tests/test_summarization.py -k list_openai_models -v`
Expected: PASS.

- [ ] **Step 7: Run the full backend test suite to check for regressions**

Run: `uv run pytest`
Expected: All PASS.

- [ ] **Step 8: Commit**

```bash
git add web/summarization.py web/schemas.py web/app.py tests/test_api.py tests/test_summarization.py
git commit -m "feat(models): add /api/models/list endpoint to discover available models for a given api_base/key"
```

---

### Task 2: Frontend — fetch button + datalist in SettingsPanel

**Files:**
- Modify: `frontend/src/lib/api.js` (add `listAvailableModels`)
- Modify: `frontend/src/components/SettingsPanel.vue` (add button, datalist, state)
- Test: `frontend/src/components/__tests__/SettingsPanel.spec.js`

**Interfaces:**
- Consumes: existing `notify` from `ui.js`; existing `form` reactive object (already has `form.api_base`/`form.api_key`/`form.model`).
- Produces: `listAvailableModels(apiBase, apiKey): Promise<{models: string[]}>` in `api.js`; no new props/emits on `SettingsPanel.vue`.

- [ ] **Step 1: Add the api.js wrapper**

Append to `frontend/src/lib/api.js`:
```js
export const listAvailableModels = (apiBase, apiKey) =>
  fetchJson(
    "/api/models/list",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_base: apiBase, api_key: apiKey }),
    },
    "获取模型列表失败",
  );
```

- [ ] **Step 2: Write the failing SettingsPanel tests**

Check `frontend/src/components/__tests__/SettingsPanel.spec.js` for how `notify`/`ui.js` are mocked (it already imports `notify` from `../lib/ui.js` — check whether the spec file mocks that module or lets it run for real against a jsdom-mounted toast root) before writing these, then add:
```js
vi.mock("../../lib/api.js", () => ({
  listAvailableModels: vi.fn(),
}));
import { listAvailableModels } from "../../lib/api.js";

describe("SettingsPanel model discovery", () => {
  beforeEach(() => vi.clearAllMocks());

  it("fetches models using the current (unsaved) form values, not localStorage", async () => {
    listAvailableModels.mockResolvedValueOnce({ models: ["deepseek-chat", "deepseek-reasoner"] });
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#api_base").setValue("https://api.example.com/v1");
    await wrapper.get("#api_key").setValue("live-unsaved-key");
    await wrapper.get("#btn-fetch-models").trigger("click");
    await flushPromises();

    expect(listAvailableModels).toHaveBeenCalledWith("https://api.example.com/v1", "live-unsaved-key");
    const options = wrapper.findAll("#model-suggestions option").map((o) => o.attributes("value"));
    expect(options).toEqual(["deepseek-chat", "deepseek-reasoner"]);
  });

  it("shows an error toast and leaves the model input usable when the fetch fails", async () => {
    listAvailableModels.mockRejectedValueOnce(new Error("获取模型列表失败: HTTP 401"));
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#btn-fetch-models").trigger("click");
    await flushPromises();

    expect(wrapper.get("#model").attributes("disabled")).toBeUndefined();
    await wrapper.get("#model").setValue("still-typeable");
    expect(wrapper.get("#model").element.value).toBe("still-typeable");
  });

  it("disables the fetch button while the request is in flight", async () => {
    let resolveFetch;
    listAvailableModels.mockReturnValueOnce(new Promise((r) => { resolveFetch = r; }));
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#btn-fetch-models").trigger("click");
    await nextTick();
    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeDefined();
    resolveFetch({ models: [] });
    await flushPromises();
    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeUndefined();
  });
});
```
Add `import { nextTick } from "vue";` and `flushPromises` from `@vue/test-utils` at the top of the file if not already imported (check first — `mount` is likely already imported from `@vue/test-utils`).

- [ ] **Step 3: Run tests to verify they fail**

Run: `npm test -- SettingsPanel`
Expected: FAIL — `#btn-fetch-models` and `#model-suggestions` don't exist yet.

- [ ] **Step 4: Add the button, datalist, and state to SettingsPanel.vue**

Add the import (line 2-3):
```js
import { reactive, ref, watch, onMounted, onBeforeUnmount } from "vue";
import { notify } from "../lib/ui.js";
import { listAvailableModels } from "../lib/api.js";
```
Add new state after `const form = reactive({ ...FIELD_DEFAULTS });` (around line 30):
```js
const availableModels = ref([]);
const fetchingModels = ref(false);

async function onFetchModels() {
  fetchingModels.value = true;
  try {
    const res = await listAvailableModels(form.api_base, form.api_key);
    availableModels.value = res.models;
    notify(`已获取 ${res.models.length} 个可用模型`, "success");
  } catch (err) {
    notify(err.message, "error");
  } finally {
    fetchingModels.value = false;
  }
}
```
Replace the 模型名称 field block (lines 117-120):
```html
          <div>
            <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">模型名称</label>
            <input id="model" v-model="form.model" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="deepseek-chat" list="model-suggestions" />
            <datalist id="model-suggestions">
              <option v-for="m in availableModels" :key="m" :value="m" />
            </datalist>
          </div>
```
Add the fetch button below the API Key field (after the `api_key` input's closing `</div>`, around line 116):
```html
        <button type="button" id="btn-fetch-models" class="vs-btn sm" :disabled="fetchingModels" @click="onFetchModels" style="align-self: flex-start;">
          <span v-if="fetchingModels" class="vs-spin" style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"></span>
          {{ fetchingModels ? '获取中...' : '获取模型列表' }}
        </button>
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `npm test -- SettingsPanel`
Expected: PASS.

- [ ] **Step 6: Run the full frontend suite to check for regressions**

Run: `npm test`
Expected: All PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/lib/api.js frontend/src/components/SettingsPanel.vue frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "feat(settings): fetch available models for the current api_base/key as datalist suggestions"
```

---

### Task 3: Build and final verification

- [ ] **Step 1: Run full backend and frontend suites**

Run: `uv run pytest` and `npm test`
Expected: All PASS.

- [ ] **Step 2: Rebuild committed frontend assets**

Run: `npm run build`

- [ ] **Step 3: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for model discovery"
```

- [ ] **Step 4: Manually smoke-test against a real provider**

Run `./serve`, open Settings, enter a real `api_base`/`api_key` (e.g. the DeepSeek default), click "获取模型列表", confirm the datalist populates and the model field still accepts free typing.

- [ ] **Step 5: Push to update the existing PR**

```bash
git push
```

- [ ] **Step 6: Request code review**

Use the `superpowers:requesting-code-review` skill on the diff since the last review of PR #53 (commits since `e3658ce`) before considering this addition done.
