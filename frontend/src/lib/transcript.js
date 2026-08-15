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
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const line = part.trim();
      if (!line.startsWith("data: ")) continue;
      let ev;
      try {
        ev = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      onEvent(ev);
    }
  }
  if (buffer.startsWith("data: ")) {
    let ev;
    try {
      ev = JSON.parse(buffer.trim().slice(6));
    } catch {
      ev = null;
    }
    if (ev) onEvent(ev);
  }
}