// Hold the Web Lock for the entire queue, including polling and manual pauses.
// In insecure contexts Web Locks may be unavailable. Use a renewable lease there
// and check it again before every write or submission (background tabs can freeze).
const name = "vidsight_batch_lock";
const leaseMs = 15000;

export function batchId() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
}

export function createBatchLock(onLost, onError) {
  const owner = batchId();
  let request;
  let unlock;
  let timer;
  let leased = false;

  function lease() {
    return JSON.parse(localStorage.getItem(name) || "null");
  }

  function held() {
    if (unlock) return true;
    if (!leased) return false;
    try {
      const current = lease();
      return current?.owner === owner && current.until > Date.now();
    } catch { return false; }
  }

  function release() {
    request?.abort();
    request = null;
    unlock?.();
    unlock = null;
    clearInterval(timer);
    try {
      if (leased && lease()?.owner === owner) localStorage.removeItem(name);
    } catch { /* The lease expires even if storage becomes unavailable. */ }
    leased = false;
  }

  function acquire(wait, ready) {
    const controller = new AbortController();
    request = controller;
    const { signal } = controller;
    function fail() {
      if (signal.aborted) return;
      release();
      onError();
    }
    if (navigator.locks?.request) {
      navigator.locks.request(name, wait ? { signal } : { ifAvailable: true }, (lock) => {
        if (signal.aborted) return;
        if (!lock) return fail();
        const lifetime = new Promise((resolve) => { unlock = resolve; });
        ready();
        return lifetime;
      }).catch(fail);
      return;
    }
    function tick() {
      if (signal.aborted) return;
      try {
        if (leased && !held()) {
          release();
          onLost();
          return;
        }
        if (!leased && lease()?.until > Date.now()) {
          if (!wait) fail();
          return;
        }
        localStorage.setItem(name, JSON.stringify({ owner, until: Date.now() + leaseMs }));
        if (leased) return;
        leased = true;
        if (held()) ready();
      } catch { fail(); }
    }
    timer = setInterval(tick, leaseMs / 3);
    tick();
  }

  return { acquire, held, release };
}
