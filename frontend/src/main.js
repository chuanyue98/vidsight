import { createApp, nextTick } from "vue";
import App from "./App.vue";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App).mount("#app");
window.__vidsightApp = app;

nextTick(async () => {
  await import("./legacy-app.js");
});
