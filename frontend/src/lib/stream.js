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
    signal.addEventListener("abort", onAbort, { once: true });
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
    return hasActive() && id === runId;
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
