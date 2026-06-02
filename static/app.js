const $ = (id) => document.getElementById(id);
const stateKeys = [
  "api_base", "api_key", "custom_prompt", "model", "temperature", "max_tokens", "chunk_chars",
  "asr_model", "asr_language", "work_dir", "max_input_chars",
  "use_llm", "allow_asr", "keep_files"
];

function saveSettings() {
  try {
    for (const key of stateKeys) {
      const el = $(key);
      if (!el) continue;
      localStorage.setItem(key, el.type === "checkbox" ? String(el.checked) : el.value);
    }
  } catch (e) {
    console.warn("LocalStorage save failed:", e);
  }
}

function loadSettings() {
  try {
    for (const key of stateKeys) {
      const el = $(key);
      if (!el) continue;
      const value = localStorage.getItem(key);
      if (value === null) continue;
      if (el.type === "checkbox") {
        el.checked = value === "true";
      } else {
        if (key === "api_key" && !value) continue;
        el.value = value;
      }
    }
  } catch (e) {
    console.warn("LocalStorage load failed:", e);
  }
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderSummary(summary) {
  $("summary_mode").textContent = summary.mode === "llm" ? "LLM Summary" : "Local Summary";
  $("summary_title").textContent = summary.title || "未命名视频";
  const box = $("summary_box");
  const overview = summary.overview ? summary.overview.split(/\\n+/).filter(Boolean) : [];
  const bullets = summary.key_points || [];
  box.innerHTML = "";
  for (const paragraph of overview) {
    const p = document.createElement("p");
    p.textContent = paragraph;
    p.style.margin = "0";
    p.style.lineHeight = "1.75";
    box.appendChild(p);
  }
  if (bullets.length) {
    const title = document.createElement("div");
    title.className = "section-title";
    title.textContent = "关键点";
    box.appendChild(title);
    const ul = document.createElement("ul");
    ul.className = "list";
    for (const item of bullets) {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    }
    box.appendChild(ul);
  }
  if (!overview.length && !bullets.length && summary.summary_text) {
    const pre = document.createElement("pre");
    pre.style.whiteSpace = "pre-wrap";
    pre.style.margin = "0";
    pre.textContent = summary.summary_text;
    box.appendChild(pre);
  }
}

function renderKeywords(keywords) {
  const node = $("keywords");
  if (!keywords || !keywords.length) {
    node.className = "empty";
    node.textContent = "暂无数据";
    return;
  }
  node.className = "";
  node.innerHTML = keywords.map((item) => `<span class="pill" style="margin:0 8px 8px 0;">${escapeHtml(item)}</span>`).join("");
}

function renderChapters(chapters) {
  const node = $("chapters");
  node.innerHTML = "";
  if (!chapters || !chapters.length) {
    node.className = "empty";
    node.textContent = "暂无数据";
    return;
  }
  node.className = "chapters";
  for (const chapter of chapters) {
    const div = document.createElement("div");
    div.className = "chapter";
    const title = document.createElement("b");
    title.textContent = chapter.title || "章节";
    const summary = document.createElement("div");
    summary.textContent = chapter.summary || "";
    div.appendChild(title);
    div.appendChild(summary);
    node.appendChild(div);
  }
}

function renderTranscript(text) {
  const node = $("transcript");
  node.className = "transcript";
  node.textContent = text || "暂无原文。";
}

function renderMeta(video, transcript) {
  const meta = $("video_meta");
  meta.innerHTML = "";
  const items = [
    ["标题", video.title],
    ["UP 主", video.owner],
    ["分 P", video.page_title || video.page_no],
    ["来源", video.source],
    ["字幕/转写行数", transcript.line_count],
  ];
  for (const [k, v] of items) {
    const line = document.createElement("div");
    line.innerHTML = `<strong>${escapeHtml(String(k))}：</strong>${escapeHtml(String(v ?? ""))}`;
    meta.appendChild(line);
  }
  const link = document.createElement("div");
  link.innerHTML = `<strong>原视频链接：</strong><a href="${escapeHtml(video.source_url)}" target="_blank" rel="noreferrer">打开原页面</a>`;
  meta.appendChild(link);
  $("player").src = video.embed_url;
}

function setStatus(text, kind = "") {
  const node = $("status");
  if (!node) return;
  node.className = `status ${kind}`.trim();
  node.textContent = text;
}

function copyTranscript() {
  const text = $("transcript").textContent;
  if (!text || text === "这里会显示完整转写文本。") return;
  navigator.clipboard.writeText(text).then(() => {
    setStatus("原文已复制到剪贴板。", "good");
  }).catch(() => {
    setStatus("复制失败，请手动选择文本复制。", "error");
  });
}

async function analyze() {
  saveSettings();
  const payload = {
    url: $("url").value.trim(),
    api_base: $("api_base").value.trim(),
    api_key: $("api_key").value,
    model: $("model").value.trim(),
    temperature: parseFloat($("temperature").value || "0.2"),
    max_tokens: parseInt($("max_tokens").value || "1800", 10),
    max_input_chars: parseInt($("max_input_chars").value || "20000", 10),
    chunk_chars: parseInt($("chunk_chars").value || "7000", 10),
    asr_model: $("asr_model").value,
    asr_language: $("asr_language").value.trim(),
    work_dir: $("work_dir").value.trim(),
    use_llm: $("use_llm").checked,
    allow_asr: $("allow_asr").checked,
    keep_files: $("keep_files").checked,
    custom_prompt: $("custom_prompt").value,
  };

  if (!payload.url) {
    setStatus("请先输入视频链接。", "error");
    return;
  }

  setStatus("正在分析，请稍候...", "");
  $("analyze").disabled = true;
  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "分析失败");
    }
    renderMeta(data.video, data.transcript);
    renderSummary(data.summary);
    renderKeywords(data.summary.keywords || []);
    renderChapters(data.summary.chapter_outline || []);
    renderTranscript(data.transcript.timestamped_text || data.transcript.plain_text || "");
    setStatus(
      data.summary.mode === "llm"
        ? "分析完成，已使用 LLM 总结。"
        : "分析完成，当前使用本地摘要。",
      "good"
    );
    localStorage.setItem("last_url", payload.url);
  } catch (error) {
    setStatus(error.message || String(error), "error");
  } finally {
    $("analyze").disabled = false;
  }
}

async function loadConfig() {
  try {
    const resp = await fetch("/api/config");
    const config = await resp.json();
    if (config.env_api_key && !$("api_key").value) {
      $("api_key").value = config.env_api_key;
    }
  } catch (e) {
    console.warn("Failed to load config:", e);
  }
}

// --- Event listeners ---

$("analyze").addEventListener("click", analyze);
$("clear").addEventListener("click", () => {
  $("summary_mode").textContent = "Summary";
  $("summary_title").textContent = "等待分析";
  $("summary_box").innerHTML = '<div class="empty">这里会显示 LLM 全文总结或本地摘要。</div>';
  $("keywords").className = "empty";
  $("keywords").textContent = "暂无数据";
  $("chapters").className = "empty";
  $("chapters").textContent = "暂无数据";
  $("transcript").className = "transcript empty";
  $("transcript").textContent = "这里会显示完整转写文本。";
  $("video_meta").innerHTML = '<div class="empty">输入链接并点击"开始分析"。</div>';
  $("player").src = "about:blank";
  setStatus("");
});

for (const key of stateKeys) {
  const el = $(key);
  if (el) {
    el.addEventListener("change", saveSettings);
    el.addEventListener("input", saveSettings);
  }
}

// --- Initialize ---

loadConfig();
loadSettings();
const lastUrl = localStorage.getItem("last_url");
if (lastUrl) $("url").value = lastUrl;
