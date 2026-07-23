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
  All requests to `/api/agent/*` endpoints must include the following header:
  ```http
  Authorization: Bearer <your_token>
  ```
  Requests without a valid header or with a mismatched token will return a `401 Unauthorized` response.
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
| `url` | string | **Required** | The target URL to analyze (e.g., Bilibili, YouTube, Douyin, web articles). |
| `use_llm` | boolean | `true` | Set to `true` to use Vidsight's LLM summarizing. Set to `false` for raw transcription/extraction. |
| `api_base` | string | `"https://api.deepseek.com/v1"` | Custom LLM provider base URL. |
| `api_key` | string | `""` | Custom LLM API key. If empty **and `api_base` is left at its default**, falls back to the server's environment variable `DEEPSEEK_API_KEY`. A custom `api_base` must bring its own `api_key` — the server never forwards its env key to a caller-specified endpoint. |
| `model` | string | `"deepseek-chat"` | The LLM model to use. |
| `temperature` | float | `0.2` | Temperature setting for LLM generation. |
| `max_tokens` | integer | `4096` | Max output tokens for LLM generation. |
| `allow_asr` | boolean | `true` | If true, enables ASR (speech-to-text) when no subtitles are found. |
| `asr_backend` | string | `"faster-whisper"` | ASR backend: `faster-whisper` or `funasr` run locally; `cloud` calls an OpenAI-compatible `/audio/transcriptions` endpoint instead (no local model download/compute). |
| `asr_model` | string | `"base"` | ASR model. For `faster-whisper`: `tiny`/`base`/`small`/`medium`/`large-v3`. For `funasr`: `paraformer-zh`/`SenseVoiceSmall`. For `cloud`: whatever model id the target endpoint expects (e.g. `whisper-1`). |
| `asr_language` | string | `"Chinese"` | Targeted ASR language. |
| `asr_api_base` | string | `"https://api.openai.com/v1"` | Only used when `asr_backend` is `cloud`. Base URL of the OpenAI-compatible ASR endpoint. |
| `asr_api_key` | string | `""` | Only used when `asr_backend` is `cloud`. If empty **and `asr_api_base` is left at its default**, falls back to the server's environment variable `ASR_API_KEY`. A custom `asr_api_base` must bring its own `asr_api_key` — same reasoning as `api_key`/`api_base` above. |
| `allow_archive` | boolean | `false` | Whether to archive/download media files locally in the archive directory. |
| `custom_prompt` | string | `""` | Custom system prompt or additional instructions for the LLM. |
| `key_point_count`| integer | `0` | Expected number of key points to extract (`0` lets the model decide, typically 5–10). |
| `show_emoji` | boolean | `false` | Instructs the LLM whether to include emojis in key points. |
| `sync_on_complete`| boolean| `false` | Automatically trigger note synchronization (Notion/Obsidian/Feishu) on completion. |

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
- **Body**:
  ```json
  {
    "job_id": "4020a4be-a6b6-419b-ab09-323e098d5786"
  }
  ```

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
| `notion_api_key`, `notion_parent_id`, `obsidian_vault_path`, `feishu_app_id`, `feishu_app_secret`, `feishu_folder_token`, `sync_on_complete` | — | (same as `/analyze`) | Note-sync config, identical semantics to the URL endpoint above. |

#### Response
Same shape as `/analyze`: `202 Accepted` with `{"job_id": "..."}`.

**Note**: the uploaded file is deleted once the job finishes (success or failure) and is not archived server-side. A local-upload record's `source_url` is just the original filename, not a fetchable URL — the "重新解析"/"重新 ASR" (reanalyze/retranscribe) actions are unavailable for these records; re-run the analysis by uploading the file again.

---

### 3. Poll Job Status
`GET /api/agent/jobs/{job_id}`

Retrieves the current state and progress messages of a queued or running job.

#### Request Headers
- `Authorization: Bearer <token>` (conditional)

#### Response
- **Status Code**: `200 OK`
- **Body Structure**:
  ```json
  {
    "status": "queued" | "running" | "done" | "cancelled" | "error",
    "message": "Current progress description string",
    "record_id": "Optional string (only present when status is done)",
    "error": "Optional string (only present when status is error)"
  }
  ```

- **States**:
  - `queued`: The job has been submitted and is waiting for an execution slot.
  - `running`: The job is active (downloading, transcribing, or summarizing).
  - `done`: The job completed successfully. Use the `record_id` to fetch the result.
  - `cancelled`: The job was cancelled before a result was saved.
  - `error`: The job failed. Look at the `error` field for details.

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
- `404 Not Found`: Job ID does not exist or has expired. Completed jobs are retained for **1 hour** before garbage collection. Jobs are persisted in SQLite; jobs interrupted by a restart are retained as `error` with a retryable interruption message.

---

### 4. Cancel Job
`DELETE /api/agent/jobs/{job_id}`

Requests cancellation of a queued or running job. Cancellation prevents later LLM, save, and archive stages from running; a currently executing ASR worker may take a short time to release because local model threads cannot be force-killed safely.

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

---

## Two Summarization Modes

The Agent API supports two distinct workflows depending on which system does the heavy lifting for synthesis:

### Mode A: Agent-Driven Summarization (`use_llm: false`)
Use this mode when the consuming agent wants to synthesize and format the transcript itself, using its own prompts, style, and context.
- **Workflow**:
  1. Submit with `"use_llm": false`.
  2. Vidsight fetches the video info, downloads audio, and executes local ASR transcription.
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

Autonomous agents often need to process lists of URLs concurrently. The Agent API manages concurrent workloads safely on the server side:

- **Concurrency Limits**: The server uses a semaphore to restrict active transcriptions, preventing local CPU/GPU exhaustion (particularly during Whisper ASR execution).
- **Queue Behavior**:
  - The maximum number of concurrent running jobs is governed by `VIDSIGHT_AGENT_MAX_JOBS` (defaults to `2`).
  - If an agent submits 10 jobs at once, all 10 are accepted immediately with a `202 Accepted` and assigned `job_id`s.
  - The first 2 jobs will enter `status: "running"`, while the remaining 8 will show `status: "queued"`.
  - As running jobs complete, queued jobs are automatically dequeued and scheduled.
- **Recommendation for Agents**: Submit all jobs in bulk, then poll their statuses concurrently or sequentially in a loop.

---

## Best Practices for Consuming Agents

1. **Avoid Context Window Explosion**:
   - Long video transcriptions can easily exceed 50,000+ tokens.
   - Instead of immediately fetching the full raw transcript, agents should first call `GET /api/analyses/{record_id}` and inspect the metadata, `chapters`, and `overview`.
   - Based on this overview, the agent can decide whether it needs to fetch the full raw transcript (`/export/text`) or if the high-level summary is sufficient.
2. **Handle Job Expiration and Restarts**:
   - A restart marks queued/running jobs as interrupted because request credentials are never persisted.
   - Re-submit an interrupted job to retry it; if polling returns `404`, the retained status has expired.
3. **Respect Throttling**:
   - Polling a job status should be done with a delay of at least **5 seconds** between requests. Faster polling offers no benefit and adds unnecessary load to the server.
