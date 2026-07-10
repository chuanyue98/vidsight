import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "./App.vue";
import { router } from "./router.js";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App);
app.use(router);
app.use(createPinia());
app.mount("#app");
