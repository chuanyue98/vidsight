import { createApp, nextTick } from "vue";
import App from "./App.vue";
import "./style.css";

document.body.classList.add("theme-light");

createApp(App).mount("#app");

nextTick(async () => {
  await import("./legacy-app.js");
});
