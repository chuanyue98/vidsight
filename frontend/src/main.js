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
app.mount("#app");
