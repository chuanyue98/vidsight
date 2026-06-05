const debugEnabled = () => {
  try {
    return import.meta.env.DEV || localStorage.getItem("vidsight_debug") === "true";
  } catch {
    return import.meta.env.DEV;
  }
};

export const debugLog = (...args) => {
  if (debugEnabled()) console.log(...args);
};

export const debugWarn = (...args) => {
  if (debugEnabled()) console.warn(...args);
};

export const reportError = (...args) => {
  console.error(...args);
};
