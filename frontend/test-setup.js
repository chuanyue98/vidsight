// Node 26 ships an experimental global `localStorage` that resolves to
// `undefined` unless the process was started with `--localstorage-file`, and it
// shadows the implementation jsdom would otherwise install on the test window.
// Without this shim every test touching storage dies with "Cannot read
// properties of undefined (reading 'setItem')" — 215 of them at the time this
// was added. Installing our own keeps the suite independent of whichever
// experimental storage flags the host Node happens to enable.

function createStorage() {
  const store = new Map();
  return {
    get length() {
      return store.size;
    },
    key(index) {
      return Array.from(store.keys())[index] ?? null;
    },
    getItem(key) {
      const k = String(key);
      return store.has(k) ? store.get(k) : null;
    },
    setItem(key, value) {
      store.set(String(key), String(value));
    },
    removeItem(key) {
      store.delete(String(key));
    },
    clear() {
      store.clear();
    },
  };
}

// Each name is defined on both globalThis and window: vitest's jsdom
// environment makes them the same object in practice, but being explicit means
// the shim survives if that ever stops being true.
for (const name of ["localStorage", "sessionStorage"]) {
  const storage = createStorage();
  for (const target of new Set([globalThis, globalThis.window].filter(Boolean))) {
    Object.defineProperty(target, name, {
      value: storage,
      configurable: true,
      writable: true,
    });
  }
}
