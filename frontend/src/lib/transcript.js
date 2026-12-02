function parseSseEvent(block) {
  const dataLines = [];
  for (const rawLine of block.split("\n")) {
    if (rawLine.startsWith("data:")) {
      dataLines.push(rawLine.slice(5).replace(/^ /, ""));
    }
  }
  if (!dataLines.length) return null;
  try {
    return JSON.parse(dataLines.join("\n"));
  } catch {
    return null;
  }
}

export async function readTranscriptStream(response, onEvent, signal) {
  if (!response || !response.body) {
    throw new Error("不含流式响应体");
  }
  if (!response.ok) {
    throw new Error(`提取失败 (HTTP ${response.status})`);
  }
  signal?.throwIfAborted();
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let ended = false;
  const cancelReader = () => reader.cancel?.().catch(() => {});
  const dispatch = (part) => {
    signal?.throwIfAborted();
    const event = parseSseEvent(part.trim());
    if (event) onEvent(event);
  };
  signal?.addEventListener("abort", cancelReader, { once: true });
  try {
    while (true) {
      const { done, value } = await reader.read();
      signal?.throwIfAborted();
      if (done) {
        ended = true;
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      buffer = buffer.replace(/\r\n/g, "\n");
      const parts = buffer.split("\n\n");
      buffer = parts.pop() ?? "";
      parts.forEach(dispatch);
    }
    buffer = (buffer + decoder.decode()).replace(/\r\n/g, "\n");
    if (buffer.trim()) buffer.split("\n\n").forEach(dispatch);
  } finally {
    signal?.removeEventListener("abort", cancelReader);
    if (!ended && !signal?.aborted) cancelReader();
    reader.releaseLock?.();
  }
}
