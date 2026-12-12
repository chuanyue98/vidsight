import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

const key = "vidsight_record_progress";
function entries() {
  try {
    const records = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(records) ? records.filter((item) => typeof item?.id === "string") : [];
  } catch { return []; }
}

export function useRecordProgress(recordId, reading) {
  const column = ref(null);
  const grid = ref(null);
  let pending = null;
  let timer;
  function flush() {
    clearTimeout(timer);
    if (!pending) return;
    const { id } = pending;
    const records = entries();
    const previous = records.find((item) => item.id === id);
    const next = [{ ...previous, ...pending }, ...records.filter((item) => item.id !== id)];
    try { localStorage.setItem(key, JSON.stringify(next.slice(0, 100))); } catch { /* Storage is optional. */ }
    pending = null;
  }
  function save(field, value) {
    if (!recordId() || !Number.isFinite(value)) return;
    const id = String(recordId());
    if (pending?.id !== id) {
      flush();
      pending = { id };
      timer = setTimeout(flush, 1000);
    }
    pending[field] = value;
  }
  function read(field) {
    const id = String(recordId());
    const value = entries().find((item) => item.id === id)?.[field];
    return Number.isFinite(value) && value > 0 ? value : 0;
  }
  function scroller() {
    return grid.value && getComputedStyle(grid.value).overflowY === "auto" ? grid.value : column.value;
  }
  function rememberReading(event) {
    const el = event.currentTarget;
    if (!reading.value || el !== scroller() || !el.clientHeight) return;
    const height = el.scrollHeight - el.clientHeight;
    if (height > 0) save("fraction", Math.min(1, Math.max(0, el.scrollTop / height)));
  }
  watch([recordId, reading], async () => {
    flush();
    // Reset before switchTab's nextTick scroll to a chapter or thought. Only
    // restoring a fraction needs to wait for v-show to reveal the reading pane.
    if (!reading.value) {
      const el = scroller();
      if (el) el.scrollTop = 0;
      return;
    }
    await nextTick();
    const el = scroller();
    if (el && reading.value) el.scrollTop = read("fraction") * Math.max(0, el.scrollHeight - el.clientHeight);
  });
  function rememberPlayback(event) {
    const el = event.currentTarget;
    if (!el.readyState) return;
    save("seconds", el.ended || el.duration - el.currentTime <= 3 ? 0 : Math.floor(el.currentTime));
    if (el.paused) flush();
  }
  function restorePlayback(event) {
    const el = event.currentTarget;
    const seconds = read("seconds");
    if (el.currentTime === 0 && seconds >= 3 && seconds < el.duration - 3 && Number.isFinite(el.duration)) {
      el.currentTime = seconds;
    }
  }
  onMounted(() => window.addEventListener("pagehide", flush));
  onBeforeUnmount(() => {
    window.removeEventListener("pagehide", flush);
    flush();
  });
  return { column, grid, rememberReading, rememberPlayback, restorePlayback };
}
