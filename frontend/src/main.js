import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "./App.vue";
import { router } from "./router.js";
import "./style.css";

const saved = localStorage.getItem("vidsight_theme");
document.body.classList.toggle("theme-light", saved === "light");

const app = createApp(App);
app.use(router);
app.use(createPinia());

// Global Vue error handler — logs render/lifecycle errors instead of
// letting them fail silently in production.
app.config.errorHandler = (err, instance, info) => {
  console.error("[Vue Error]", err, info);
};

// Catch promise rejections that no component handled, so they surface in
// the console rather than disappearing silently.
window.addEventListener("unhandledrejection", (event) => {
  console.error("[Unhandled Promise Rejection]", event.reason);
});

app.mount("#app");
