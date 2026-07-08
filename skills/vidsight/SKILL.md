# Vidsight Skill for Claude Code

This skill enables Claude to transcribe, analyze, and summarize videos (Bilibili, YouTube, Douyin) or articles using the Vidsight task-based Agent API.

---

## Configuration

To interact with the Vidsight API, Claude expects the following environment variables to be set in your terminal environment:

- `VIDSIGHT_BASE_URL`: The base URL where your Vidsight instance is running (e.g., `http://localhost:3000` or `http://192.168.1.100:3000`).
- `VIDSIGHT_AGENT_TOKEN`: (Optional) The bearer authentication token matching the server's `VIDSIGHT_AGENT_TOKEN` environment variable.

---

## Usage Workflow

When asked to analyze or summarize a video or article URL:

### 1. Submit the Analysis Request
Post a JSON payload to `POST /api/agent/analyze`.

```bash
curl -X POST "$VIDSIGHT_BASE_URL/api/agent/analyze" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $VIDSIGHT_AGENT_TOKEN" \
  -d '{
    "url": "https://www.bilibili.com/video/BV1xx411c7Xz",
    "use_llm": true
  }'
```

**Response (202 Accepted):**
```json
{
  "job_id": "4020a4be-a6b6-419b-ab09-323e098d5786"
}
```

### 2. Poll for Completion
Poll `GET /api/agent/jobs/{job_id}` until the status is `"done"` or `"error"`. Wait **5–10 seconds** between polling attempts.

```bash
curl -s -H "Authorization: Bearer $VIDSIGHT_AGENT_TOKEN" \
  "$VIDSIGHT_BASE_URL/api/agent/jobs/4020a4be-a6b6-419b-ab09-323e098d5786"
```

**Response (200 OK):**
```json
{
  "status": "done",
  "message": "摘要生成完成",
  "record_id": "BV1xx411c7Xz"
}
```

### 3. Retrieve Results
Fetch the finalized structured summary or transcripts:

- **Option A: Export Markdown (Recommended for knowledge base ingestion)**
  ```bash
  curl -s -H "Authorization: Bearer $VIDSIGHT_AGENT_TOKEN" \
    "$VIDSIGHT_BASE_URL/api/analyses/BV1xx411c7Xz/export/markdown"
  ```
- **Option B: Retrieve raw transcript text**
  ```bash
  curl -s -H "Authorization: Bearer $VIDSIGHT_AGENT_TOKEN" \
    "$VIDSIGHT_BASE_URL/api/analyses/BV1xx411c7Xz/export/text"
  ```
- **Option C: Fetch structured JSON (includes metadata, highlights, chapters)**
  ```bash
  curl -s -H "Authorization: Bearer $VIDSIGHT_AGENT_TOKEN" \
    "$VIDSIGHT_BASE_URL/api/analyses/BV1xx411c7Xz"
  ```

---

## Summarization Modes

- **Vidsight-Driven Summarization (`use_llm: true`)**: Uses Vidsight's configured LLM API key and prompts to generate structured summaries. Useful for hands-off summaries.
- **Agent-Driven Summarization (`use_llm: false`)**: Simply transcribes the media via local Whisper ASR and saves metadata. The agent (Claude) then downloads the raw text/markdown and performs custom analysis/summarization in its own context. Recommended for highly customized summaries.

---

## Detailed Specifications

For complete API options, error codes, and bulk concurrency behavior, refer to the [Vidsight Agent API Specification](file:///home/cy/github/chuanyue98/vidsight/docs/agent-api.md).
