export function abortableSleep(signal, ms) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(Object.assign(new Error("操作已被取消"), { name: "AbortError" }));
      return;
    }
    const handle = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(handle);
      reject(Object.assign(new Error("操作已被取消"), { name: "AbortError" }));
    }
    signal.addEventListener("abort", onAbort);
  });
}

export function createRunTracker() {
  let runId = 0;
  let abortController = null;

  function begin() {
    if (abortController) abortController.abort();
    abortController = new AbortController();
    runId += 1;
    return { runId, signal: abortController.signal };
  }

  function isActive(id) {
    return id === runId;
  }

  function cancel() {
    if (abortController) {
      abortController.abort();
      abortController = null;
    }
  }

  function hasActive() {
    return abortController !== null;
  }

  return { begin, isActive, cancel, hasActive };
}

export async function readSSEStream(res, { onData, onError } = {}) {
  if (!res.body) throw new Error("未收到有效的响应流");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();

      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || !trimmed.startsWith("data: ")) continue;

        let data;
        try {
          data = JSON.parse(trimmed.slice(6));
        } catch {
          onError?.(trimmed);
          continue;
        }
        onData?.(data);
      }
    }
  } finally {
    reader.releaseLock();
  }
  return buffer;
}
