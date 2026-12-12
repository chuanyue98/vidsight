# Vidsight Agent API Specification

The Vidsight Agent API provides a task-based, asynchronous HTTP interface designed specifically for autonomous agents (such as Claude Code, Hermes, or custom scrapers/pipelines) to programmatically submit content for analysis, monitor progress, and retrieve structured results.

---

## Architecture Overview

Since video transcription and large language model (LLM) analysis can take a significant amount of time (often exceeding typical HTTP timeout limits), the Agent API uses a standard **Submit → Poll → Fetch** workflow.

```
+---------------+                    +-----------------------------+
|               |  1. POST /analyze  |                             |
|               |------------------->|  Vidsight Web Server        |
|               |  (Returns Job ID)  |  (Queues job via Semaphore) |
|               |                    +-----------------------------+
|               |                                   |
|   Consumer    |  2. GET /jobs/{id}                | 3. Runs AnalysisService
|    Agent      |------------------->---------------+ (ASR / LLM processing)
|               |  (Poll status)                    |
|               |                                   v
|               |  4. GET result endpoints           |
|               |------------------->---------------+ (Saves to library.db)
+---------------+                                   
```

1. **Submit**: The agent submits an analysis request via `POST /api/agent/analyze`.
2. **Poll**: The agent polls `GET /api/agent/jobs/{job_id}` at regular intervals (recommended 5–10 seconds) to check status.
3. **Fetch**: Once the job is completed (`status: "done"`), the agent retrieves the final structured analysis or exported text using the returned `record_id`.

---

## Authentication

Authentication is controlled by the server-side environment variable `VIDSIGHT_AGENT_TOKEN`.

- **If `VIDSIGHT_AGENT_TOKEN` is set**:
  Programmatic requests to `/api/agent/*` endpoints must include the following header (the same-origin Web UI is exempt):
  ```http
  Authorization: Bearer <your_token>
  ```
  Programmatic requests without a valid header or with a mismatched token return `401 Unauthorized`. This token is not whole-application authentication; the service remains a single-user local workbench.
- **If `VIDSIGHT_AGENT_TOKEN` is NOT set or is empty**:
  No token verification is performed. This is useful for zero-config local development.

### Origin check on writes

All `POST`/`PUT`/`PATCH`/`DELETE` requests to the server — including `/api/agent/*` — are additionally rejected with `403` if the request carries an `Origin` or `Referer` header that doesn't match the server's own `Host` header (this blocks CSRF from a browser tab, see `RejectCrossOriginWritesMiddleware` in `web/app.py`). Typical agent clients (`curl`, `requests`, `httpx`, server-to-server scripts) don't send either header and are unaffected. If your agent runs inside a browser context, or your deployment sits behind a reverse proxy that doesn't forward the original `Host` (so the app sees a different `Host` than what the client's `Origin` reflects), you may need to send a matching `Host`/no `Origin` header, or fix the proxy's `Host` forwarding.

---

## Endpoints

### 1. Submit Analysis Job
`POST /api/agent/analyze`

Submits a new URL (video, article, etc.) to be transcribed and analyzed.

#### Request Headers
- `Content-Type: application/json`
- `Authorization: Bearer <token>` (conditional)

#### Request Body
The request payload maps to `AnalyzeRequest` in Pydantic. Key fields include:

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `url` | string | **Required** | The target URL to analyze (e.g., Bilibili, YouTube, Douyin, NetEase Cloud Music, web articles). |
| `use_llm` | boolean | `true` | Set to `true` to use Vidsight's LLM summarizing. Set to `false` for local extractive summarization without an LLM. |
| `api_base` | string | `"https://api.deepseek.com/v1"` | Custom LLM provider base URL. |
| `api_key` | string | `""` | Custom LLM API key. If empty **and `api_base` is left at its default**, falls back to the server's environment variable `DEEPSEEK_API_KEY`. A custom `api_base` must bring its own `api_key` — the server never forwards its env key to a caller-specified endpoint. |
| `model` | string | `"deepseek-chat"` | The LLM model to use. |
| `temperature` | float | `0.2` | Temperature setting for LLM generation. |
| `max_tokens` | integer | `4096` | Max output tokens for LLM generation. |
| `allow_asr` | boolean | `true` | If true, enables ASR (speech-to-text) when no subtitles are found. |
| `asr_backend` | string | `"faster-whisper"` | ASR backend: `faster-whisper` or `funasr` run locally; `cloud` calls an OpenAI-compatible `/audio/transcriptions` endpoint instead (no local model download/compute). |
| `asr_model` | string | `"base"` | ASR model. For `faster-whisper`: `tiny`/`base`/`small`/`medium`/`large-v3`/`large-v3-turbo`/`turbo`. For `funasr`: `paraformer-zh`/`SenseVoiceSmall`. For `cloud`: whatever model id the target endpoint expects (e.g. `whisper-1`). |
| `asr_language` | string | `"Chinese"` | Targeted ASR language. |
| `asr_api_base` | string | `"https://api.openai.com/v1"` | Only used when `asr_backend` is `cloud`. Base URL of the OpenAI-compatible ASR endpoint. |
| `asr_api_key` | string | `""` | Only used when `asr_backend` is `cloud`. If empty **and `asr_api_base` is left at its default**, falls back to the server's environment variable `ASR_API_KEY`. A custom `asr_api_base` must bring its own `asr_api_key` — same reasoning as `api_key`/`api_base` above. |
| `allow_archive` | boolean | `false` | Whether to archive/download media files locally in the archive directory. |
| `custom_prompt` | string | `""` | Custom system prompt or additional instructions for the LLM. |
| `key_point_count`| integer | `0` | Expected number of key points to extract (`0` lets the model decide, typically 5–10). |
| `show_emoji` | boolean | `false` | Instructs the LLM whether to include emojis in key points. |
| `sync_on_complete`| boolean| `false` | Automatically trigger note synchronization (Notion/Obsidian/Feishu) on completion. |
| `extract_only` | boolean | `false` | Save raw metadata, native text/subtitles, and media links without ASR, OCR, or LLM summarization. The saved record has `summary.mode: "raw"`. |
| `model_modality` | string | `"auto"` | Choose `auto`, `text`, `vision`, or `video` for the summarization model. |
| `enable_ocr` | boolean | `true` | Allow automatic OCR on extracted images during full analysis. |
| `force` | boolean | `false` | Bypass reuse and run the requested analysis or extraction again. See [Duplicate Submissions](#duplicate-submissions). |

Other accepted parameters (all optional, same meaning as the server-side `AnalyzeRequest` schema):

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `force_asr` | boolean | `false` | Skip source subtitles and use the configured ASR backend. |
| `max_input_chars` | integer | `20000` | Maximum transcript characters sent to the LLM (range 100–200000). Longer input uses chunked map-reduce summarization; at most 60 chunks are processed. |
| `chunk_chars` | integer | `7000` | Chunk size used when the transcript is summarized in pieces (range 10–50000). |
| `request_timeout` | float | `60` | Timeout in seconds for each LLM HTTP request (range 1–600). |
| `keep_files` | boolean | `false` | Accepted for compatibility; only standalone `vidsight summarize --keep-files` retains intermediate files. The Web/Agent analysis workflow does not implement this flag. |
| `zhihu_cookies` | string | `""` | Cookie string for fetching Zhihu content that requires a login. |
| `notion_api_key`, `notion_parent_id`, `obsidian_vault_path`, `feishu_app_id`, `feishu_app_secret`, `feishu_folder_token` | string | `""` | Credentials/targets used by `sync_on_complete`. Same semantics as `/analyze/local`. |

`work_dir` is also accepted by the schema but is an internal option and is not documented for agent use.

*Example JSON payload:*
```json
{
  "url": "https://www.bilibili.com/video/BV1xx411c7Xz",
  "use_llm": true,
  "asr_model": "base",
  "allow_archive": false
}
```

#### Response
- **Status Code**: `202 Accepted`
- **Body** (new analysis queued):
  ```json
  {
    "job_id": "4020a4be-a6b6-419b-ab09-323e098d5786",
    "reused": false
  }
  ```
- **Body** (existing record reused, see below): the job is already `done`:
  ```json
  {
    "job_id": "9b1d0c57-2f0e-4c53-8a7e-3c1f5b1e7d20",
    "reused": true,
    "record_id": "bilibili:BV1xx411c7Xz"
  }
  ```

#### Duplicate Submissions
Before queuing URL work, the server looks up the stored `source_url` after trimming whitespace. For URLs without a query or fragment it also checks trailing-slash variants. Short links and changes to query parameters can miss this initial lookup. Once a queued job resolves the platform ID, it may still find a record to reuse.

- Full analysis skips raw records and failed summaries during reuse. With `extract_only: true`, a valid saved raw or summarized record can satisfy the request.
- If the initial lookup finds a reusable record, the server creates a `done` job with the existing `record_id` and returns `reused: true`. A queued job returns `reused: false` at submission.
- Either `force: true` or `force_asr: true` bypasses URL reuse. Local-file uploads are deduplicated by their SHA-256 content hash unless `force: true` is supplied.

To re-run an analysis of a URL that is already in the library, send `"force": true`. The web UI also reuses existing results by default; its explicit "重新解析" action always forces a fresh run through a separate endpoint (`POST /api/analyses/{id}/reanalyze`).

---

### 2. Submit Local File Analysis Job
`POST /api/agent/analyze/local`

Uploads a local audio/video file for background transcription and analysis, instead of pulling content from a URL. Useful when the source media isn't hosted anywhere the server can reach.

#### Request Headers
- `Content-Type: multipart/form-data`
- `Authorization: Bearer <token>` (conditional)

#### Request Body
Sent as multipart form fields (not JSON), since this endpoint accepts a file upload:

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `file` | file | **Required** | The audio/video file to transcribe. Subject to the server's configured upload size limit (`VIDSIGHT_MAX_UPLOAD_BYTES`, default 2GB). |
| `use_llm`, `api_base`, `api_key`, `model`, `temperature`, `custom_prompt`, `key_point_count`, `show_emoji` | — | (same as `/analyze`) | Summarization config, identical semantics to the URL endpoint above. |
| `asr_model`, `asr_language`, `asr_backend`, `asr_api_base`, `asr_api_key` | — | (same as `/analyze`) | ASR config, identical semantics to the URL endpoint above. |
| `notion_api_key`, `notion_parent_id`, `obsidian_vault_path`, `feishu_app_id`, `feishu_app_secret`, `feishu_folder_token`, `sync_on_complete` | — | (same as `/analyze`) | Note-sync config, identical semantics to URL endpoint above. |
| `force` | boolean | `false` | Re-run analysis even when an existing record with the same SHA-256 hash exists in the library. |

#### Response
`202 Accepted` with `{"job_id": "...", "reused": false}`. If an identical file was analyzed previously, returns `{"job_id": "...", "reused": true, "record_id": "..."}`; pass the form field `force=true` to run it again.

**Note**: the uploaded file is deleted once the job finishes (success or failure) and is not archived server-side. A local-upload record's `source_url` is just the original filename, not a fetchable URL — the "重新解析"/"重新 ASR" (reanalyze/retranscribe) actions are unavailable for these records; re-run the analysis by uploading the file again.

---

### 3. Poll Job Status
`GET /api/agent/jobs/{job_id}`

Retrieves the current state and progress messages of a job, whether it is queued, running, or finished.

#### Request Headers
- `Authorization: Bearer <token>` (conditional)

#### Response
- **Status Code**: `200 OK`
- **Body Structure**:
  ```json
  {
    "status": "queued" | "paused" | "running" | "done" | "cancelled" | "error",
    "message": "Current progress description string",
    "step": 0,
    "stage": "asr",
    "download_progress": null,
    "asr_progress": 0.45,
    "video": { "title": "...", "owner": "...", "duration": 123 },
    "created_at": 1767225600.123,
    "elapsed_seconds": 42.5,
    "reused": false,
    "record_id": "Optional string (only present when status is done)",
    "error": "Optional string (only present when status is error)"
  }
  ```

- **Fields**:
  - `step`: Integer `0`–`4` for the current stage, or `null` before the first stage starts. `0` fetching video info, `1` parsing / running ASR, `2` transcript obtained, `3` generating the summary, `4` record saved. Once `done`, it stays at the last stage reached.
  - `stage`: Optional stage hint while `step == 1` (e.g. `"download"` or `"asr"`).
  - `download_progress` / `asr_progress`: Optional float progress fractions (`0.0`–`1.0`) reported while `step == 1`.
  - `video`: Metadata of the content (`title`, `owner`, `duration`, `platform`, and so on), or `null` until it has been resolved. For a reused job it holds the stored record's `id`, `title`, `owner`, `platform`, `source`, and `duration`.
  - `created_at`: Unix timestamp (seconds) when the job was created.
  - `elapsed_seconds`: Seconds from creation to completion, or to now while the job is still active.
  - `reused` stays available in SQLite and indicates reuse of a completed analysis. Concurrent identical submissions can share a job ID before any record exists.
  - `record_id` identifies the result. Wait for `done` before fetching it.
  - `error` and `error_code` describe a failure. Platform codes include `login_required`, `session_required` (a session is required but login was not specified), `verification_required`, `preview_only` (the source supplied only a preview or metadata), `rate_limited`, `not_found`, `timeout` and `network_error`.
  - `queue_position` counts from one. Use `can_pause`, `can_resume`, `can_cancel` and `can_retry` to determine available actions.

- **States**:
  - `queued`: The job has been submitted and is waiting for an execution slot.
  - `paused` keeps its waiting slot until resumed or cancelled.
  - `running`: The job is active (downloading, transcribing, or summarizing).
  - `done`: The job completed successfully. Use the `record_id` to fetch the result. This includes a job that was cancelled after its record was already saved (its message then reads "记录已保存；取消请求只中止了收尾任务").
  - `cancelled`: The job was cancelled before a result was saved.
  - `error`: The job failed. Look at the `error` field for details. A job that runs longer than **30 minutes** is stopped and ends in `error` with the message `任务执行超时 (最大限制 30 分钟)`.

*Example - Job Running:*
```json
{
  "status": "running",
  "message": "未找到在线字幕，正在使用 Whisper [base] 进行本地 ASR 语音转写..."
}
```

*Example - Job Completed:*
```json
{
  "status": "done",
  "message": "摘要生成完成",
  "step": 4,
  "video": { "title": "...", "owner": "...", "duration": 615 },
  "created_at": 1767225600.123,
  "elapsed_seconds": 97.8,
  "reused": false,
  "record_id": "bilibili:BV1xx411c7Xz"
}
```

Note: `record_id` is namespaced as `{platform}:{external_id}` (bilibili multi-part pages further suffix `:p{page_no}`, e.g. `bilibili:BV1xx411c7Xz:p2`) so cross-platform id collisions and multi-part bilibili pages can't overwrite each other's stored record. Treat it as an opaque identifier.

*Example - Job Failed:*
```json
{
  "status": "error",
  "message": "任务执行失败",
  "error": "VideoSummaryError: Whisper transcription failed: model execution timeout"
}
```

#### Error Statuses
- `401 Unauthorized`: Token verification failed.
- `404 Not Found` means the job ID is unknown or expired. Completed job metadata stays in SQLite for about seven days. In-memory retry information expires after about one hour or when the process exits.

#### History and queue controls

`GET /api/agent/jobs?limit=50&offset=0` returns `{ "items": [...], "total": n }`. Active tasks come first. The maximum page size is 200. Each entry includes its `id`, status, progress, display label and available actions.

| Request | Effect |
| --- | --- |
| `POST /api/agent/jobs/{job_id}/pause` | Keep a queued task in a waiting slot without starting it. |
| `POST /api/agent/jobs/{job_id}/resume` | Return a paused task to the end of the queue. |
| `POST /api/agent/jobs/{job_id}/retry` | Return HTTP 202 and a `job_id` for an eligible failed or cancelled URL request. |

A state conflict returns HTTP 409. Check `can_retry` before retrying. The server discards uploads and omits credentials from persisted job history. Resubmit the original request if the current process cannot safely reconstruct it.


---

### 4. Cancel Job
`DELETE /api/agent/jobs/{job_id}`

Requests cancellation of a queued, paused or running job. Cancellation stops subsequent summary chunks, retries and merge calls. Requests already sent to a provider can still complete and incur charges. An ASR worker or a database write already in progress may also finish before its resources are released.

#### Response
- **Status Code**: `202 Accepted`, returned whether or not the cancellation changed anything.
- **Body**: the job's state after the request:
  ```json
  {
    "status": "cancelled",
    "message": "任务已取消"
  }
  ```
- **Outcomes**:
  - A queued, paused or running job with no saved record becomes `cancelled`.
  - If the record was already saved when the cancel arrived, the job becomes `done` with the message `记录已保存；取消请求只中止了收尾任务`. The result is kept, so poll for `record_id` as usual instead of resubmitting. Re-parsing would spend LLM tokens again on a record that exists.
  - A job that has already finished (`done`, `error`, or `cancelled`) is returned unchanged, and its status is not overwritten.
- **Errors**: `404 Not Found` if the job ID is unknown or has expired.

---

### 5. Retrieve Results (Existing Endpoints)

Once a job's status is `done`, use the returned `record_id` (an opaque `{platform}:{external_id}` string, e.g. `bilibili:BV1xx411c7Xz`) to pull the results.

#### A. Fetch Full Structured Analysis JSON
`GET /api/analyses/{record_id}`
- **Response**: JSON containing the full content profile: metadata, summary overview, key highlights, chapter segments, tags, and full timestamped transcripts.

#### B. Export Combined Summary and Transcript Markdown
`GET /api/analyses/{record_id}/export/markdown`
- **Response**: A formatted Markdown document including metadata, summary sections, and full transcript. Recommended for direct ingestion into LLMs or knowledge wikis.

#### C. Export Plain Transcript Text
`GET /api/analyses/{record_id}/export/text`
- **Response**: A plain-text dump of the transcribed audio lines without HTML/Markdown formatting or metadata.

#### D. Ask a Question About a Record
`POST /api/analyses/{record_id}/ask`

Answers a question using only the record's transcript. Requires an LLM key, either in the body (`api_key`) or configured on the server for the default `api_base`.

- **Body** (JSON, key fields): `question` (required, non-empty), `history` (optional list of `{"role": "user" | "assistant", "content": "..."}` turns; only the last 6 are used), `api_base`, `api_key`, `model`, `temperature`, `max_tokens`, `max_input_chars`, `request_timeout`.
- **Response**: `200 OK` with
  ```json
  {
    "answer": "作者的核心观点是……",
    "truncated": false
  }
  ```
  `truncated` is `true` when the transcript was longer than `max_input_chars` (default 20000) and its tail was dropped before the question was sent. The answer may then be based on incomplete content.
- **Errors**: `400` for an empty question, a missing API key, or a record with no text; `404` if the record does not exist; `502` if the LLM call fails.

---

## Raw Extraction and On-Demand Processing

### Extract a URL

`POST /api/agent/extract` returns the extracted result in the same request. The JSON body requires `url`. `include_ocr`, `save_to_library`, `allow_archive`, and `force` all default to `false`. Use `include_ocr: true` to request OCR during extraction. Media archiving requires `save_to_library: true`. This endpoint uses the Agent Token rules above and does not run ASR or an LLM.

The response includes `extracted`, `saved_id`, and `reused`. With `save_to_library: true` it also includes `record`. A freshly saved extraction has `summary.mode: "raw"`. With saving enabled and `force: false`, the server can reuse a valid raw or summarized record. `force: true` reruns extraction and can refresh a raw record, but never replaces an existing summary. When a summary is protected this way, `extracted` contains the fresh extraction while `record` contains the saved result and `reused` is `true`.

### Run OCR on a saved record

`POST /api/analyses/{record_id}/ocr` accepts an optional JSON body with `max_images` (default `10`, range `1`–`30`). It updates the stored blocks and transcript when text is recognized and returns `status`, `ocr_text`, `blocks`, and `transcript`. Existing timed subtitles retain their timestamps. A successful response may contain empty `ocr_text` when no text was recognized.

### Summarize a saved record

`POST /api/analyses/{record_id}/resummarize` accepts JSON settings such as `use_llm`, `api_base`, `api_key`, `model`, `model_modality`, and `custom_prompt`. It uses the saved transcript and compatible image or archived media inputs. It returns `{"status": "ok", "summary": {...}}` and persists the new summary while retaining stored ASR metadata. A record with no usable text or media returns `400`.

---

## Two Summarization Modes

The Agent API supports two distinct workflows depending on which system does the heavy lifting for synthesis:

### Mode A: Agent-Driven Summarization (`use_llm: false`)
Use this mode when the consuming agent wants to synthesize and format the transcript itself, using its own prompts, style, and context.
- **Workflow**:
  1. Submit with `"use_llm": false`.
  2. Vidsight reads native text/subtitles when available, or uses the configured ASR backend if needed and permitted. It stores the transcript with a local extractive summary and does not call a summarization LLM.
  3. Once job is `done`, the agent pulls `/api/analyses/{record_id}/export/text`.
  4. The agent processes the raw transcript using its own internal model.
- **Benefits**: Saves LLM tokens on the Vidsight side; gives the consuming agent full control over the summary format, style, and tone.

### Mode B: Vidsight-Driven Summarization (`use_llm: true`)
Use this mode to leverage Vidsight's built-in summarizing pipeline.
- **Workflow**:
  1. Submit with `"use_llm": true` (default). Provide an `api_key` in the request body, or configure the server with `DEEPSEEK_API_KEY`.
  2. Vidsight transcribes the video and sends the transcript to the designated LLM to generate standard chapter summaries, key takeaways, and overview structure.
  3. Once job is `done`, the agent pulls `/api/analyses/{record_id}/export/markdown` to retrieve a clean, ready-to-use markdown page.
- **Benefits**: Minimizes code complexity for the consuming agent; leverages Vidsight's optimized prompting pipeline out of the box.

---

## Bulk and Concurrent Submissions

Run one server worker. Each process schedules up to `VIDSIGHT_AGENT_MAX_JOBS` active jobs (default 2) and `VIDSIGHT_AGENT_MAX_QUEUE` waiting jobs (default 20, including paused jobs). A queue size of 0 allows immediate execution only. Identical in-flight inputs with the same configuration share an ID. Limit outstanding submissions, retain accepted IDs, and back off on HTTP 429 before retrying the remaining inputs.

---

## Best Practices for Consuming Agents

1. **Avoid Context Window Explosion**:
   - Long video transcriptions can easily exceed 50,000+ tokens.
   - Instead of immediately fetching the full raw transcript, agents should first call `GET /api/analyses/{record_id}` and inspect the metadata, `chapters`, and `overview`.
   - Based on this overview, the agent can decide whether it needs to fetch the full raw transcript (`/export/text`) or if the high-level summary is sufficient.
2. **Handle Job Expiration and Restarts**:
   - A restart marks queued, paused and unfinished running jobs as `error` with `error_code` set to `interrupted`. A running job whose saved record still exists becomes `done`, even when final cleanup was interrupted.
   - Re-submit an interrupted job to retry it; if polling returns `404`, the retained status has expired.
   - Submitting a URL that is already in the library returns `reused: true` straight away with the existing `record_id`. Send `"force": true` only when a fresh analysis is really wanted (for example, with a different `custom_prompt`).
3. **Respect Throttling**:
   - Polling a job status should be done with a delay of at least **5 seconds** between requests. Faster polling offers no benefit and adds unnecessary load to the server.
