export function debounce(fn, delayMs) {
  let handle = null;
  const debounced = (...args) => {
    clearTimeout(handle);
    handle = setTimeout(() => fn(...args), delayMs);
  };
  debounced.cancel = () => {
    clearTimeout(handle);
    handle = null;
  };
  return debounced;
}
