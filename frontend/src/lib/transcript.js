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

export async function readTranscriptStream(response, onEvent) {
  if (!response || !response.body) {
    throw new Error("不含流式响应体");
  }
  if (!response.ok) {
    throw new Error(`提取失败 (HTTP ${response.status})`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = buffer.replace(/\r\n/g, "\n");
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const ev = parseSseEvent(part.trim());
      if (ev) onEvent(ev);
    }
  }
  buffer = (buffer + decoder.decode()).replace(/\r\n/g, "\n");
  if (buffer.trim()) {
    for (const part of buffer.split("\n\n")) {
      const ev = parseSseEvent(part.trim());
      if (ev) onEvent(ev);
    }
  }
}
