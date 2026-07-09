# Model Service: Auto-Discover Available Models — Design

## Problem

The "模型服务" (LLM) section of Settings requires the user to already know the exact model id string for their provider (e.g. `deepseek-chat`, `gpt-4o-mini`, `moonshot-v1-8k`). There's no presets and no way to discover what's actually available for the API base/key just entered — the user has to look it up externally and type it in blind.

## Scope

- Provider switching stays exactly as it is today: free-text `API Base URL` + `API Key` fields, no preset provider list (explicitly decided against presets — user wants pure manual entry).
- New: a way to fetch the list of models available for whatever base/key is currently typed into the form, surfaced as autocomplete suggestions on the existing model-name field.
- Out of scope: ASR model selection (already a fixed local Whisper size dropdown, unrelated to a remote provider), any change to how the analyze/ask/rewrite/proofread flows call the LLM, any persistence of the fetched list.

## Architecture

### Backend

New helper in `web/summarization.py`, alongside the existing `normalize_api_base`/`openai_chat_completion`:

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

This mirrors `openai_chat_completion`'s error handling exactly (same exception types, same `VideoSummaryError` conversion, same Chinese message style) and reuses `normalize_api_base` so the same base-URL normalization rules apply (trailing slash, `/chat/completions` stripping, missing `/v1`).

New endpoint in `web/app.py`:

```python
class ModelListRequest(BaseModel):
    api_base: str
    api_key: str

@app.post("/api/models/list")
async def list_models(request: ModelListRequest) -> dict[str, Any]:
    try:
        models = await run_in_threadpool(list_openai_models, request.api_base, request.api_key)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"models": models}
```

(`ModelListRequest` can live in `web/schemas.py` alongside the other request models, following existing convention.)

### Frontend

`frontend/src/lib/api.js`:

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

`frontend/src/components/SettingsPanel.vue`, in the `sec-llm` card:
- A new "获取模型列表" button next to the 模型名称 field.
- New local state: `availableModels = ref([])`, `fetchingModels = ref(false)`.
- Click handler calls `listAvailableModels(form.api_base, form.api_key)` — using the **live form values**, not the persisted `localStorage` config, so the user can test before saving.
- On success: `availableModels.value = res.models`, `notify(`已获取 ${res.models.length} 个可用模型`, "success")`.
- On failure: `notify(err.message, "error")`; `availableModels` is left as whatever it was (not cleared), so a transient failure doesn't punish a list the user already fetched successfully earlier in the same session.
- Button shows a spinner and disables while `fetchingModels` is true (same visual pattern as the existing "同步笔记" button in WorkbenchPanel).
- The 模型名称 `<input>` gains `list="model-suggestions"`; a `<datalist id="model-suggestions">` renders an `<option>` per entry in `availableModels`. The field stays a free-text input — datalist only adds suggestions, so custom/unlisted model ids can still be typed, and if the fetch is never used or fails, the field behaves exactly as it does today.

## Data Flow

1. User types/edits `API Base URL` and `API Key` in Settings (unsaved, form-local state).
2. User clicks "获取模型列表".
3. Frontend POSTs the current form values to `/api/models/list`.
4. Backend calls `GET {normalized_base}/models` with those credentials, parses the OpenAI-shaped `{"data": [{"id": ...}, ...]}` response, returns a sorted id list.
5. Frontend populates the datalist; user picks a suggestion or keeps typing freely.
6. User clicks "保存配置" (existing, unchanged) — whatever string is currently in the model field is what gets persisted, exactly as today.

## Error Handling

- Upstream HTTP error (e.g. 401 invalid key, 404 provider has no `/models` endpoint) → `VideoSummaryError` → HTTP 400 with a Chinese detail message → frontend shows it via `notify(..., "error")`.
- Network/timeout error → same path, distinct message text.
- Malformed/unexpected response body (missing `data` array, non-dict items) → same path, generic "无法解析的响应" message rather than a raw stack trace or silent empty list.
- No retry logic; the button can simply be clicked again.

## Testing

**Backend** (`tests/test_api.py` or a new `tests/test_models_list.py`, following existing test file conventions):
- `list_openai_models` returns a sorted id list on a well-formed response (mock `urllib.request.urlopen`).
- HTTPError, URLError, and TimeoutError each raise `VideoSummaryError` with the expected message.
- A response missing `data` or with malformed items raises `VideoSummaryError` instead of an unhandled exception.
- `POST /api/models/list` returns `{"models": [...]}` on success and a 400 with the error detail on failure (FastAPI `TestClient`).

**Frontend** (`frontend/src/components/__tests__/SettingsPanel.spec.js`):
- Clicking "获取模型列表" calls `listAvailableModels` with the current (unsaved) `form.api_base`/`form.api_key`, not values read back from `localStorage`.
- On success, the datalist's `<option>` list matches the returned models and a success toast fires.
- On failure, an error toast fires, the model text input is unaffected (still editable, no crash), and any previously-fetched datalist options are left untouched.
- The button is disabled and shows a spinner while the request is in flight.

## Notes on branch placement

Per explicit instruction, this feature lands on the already-open `feat/chat-markdown-and-busy-state` branch (PR #53) rather than a new branch, even though it's unrelated to that PR's chat-drawer scope.
