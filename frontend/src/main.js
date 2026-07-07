import { createApp, nextTick } from "vue";
import App from "./App.vue";
import { router } from "./router.js";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App);
app.use(router);
const mountedApp = app.mount("#app");

window.__vidsightApp = mountedApp;
window.__vidsightRouter = router;

nextTick(async () => {
  await import("./legacy-app.js");
});
