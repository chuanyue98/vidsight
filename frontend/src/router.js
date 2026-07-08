import { createRouter, createWebHashHistory } from 'vue-router';
import { notify } from './lib/ui.js';

// Vue Router 主要用来同步多屏布局的 URL；具体屏幕的显隐由 App.vue 的
// activeScreen 状态驱动。组件模板留空避免生产构建下的运行时编译警告。
const routes = [
  {
    path: '/',
    name: 'home',
    component: { render: () => null }
  },
  {
    path: '/library',
    name: 'library',
    component: { render: () => null }
  },
  {
    path: '/processing',
    name: 'processing',
    component: { render: () => null }
  },
  {
    path: '/settings',
    name: 'settings',
    component: { render: () => null }
  },
  {
    path: '/workbench/:id',
    name: 'workbench',
    component: { render: () => null }
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/'
  }
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes
});

// Guard route transitions during active tasks (e.g. proofreading)
router.beforeEach((to) => {
  const app = window.__vidsightApp;
  if (to.name === 'workbench' && app?.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(app.proofreadingVideoId)) {
      notify("AI 字幕校对进行中，请稍候再切换", "info");
      return false; // Aborts the navigation and keeps the current URL
    }
  }
});

// Sync router transitions to App.vue's screen state
router.afterEach((to) => {
  const app = window.__vidsightApp;
  if (!app?.showScreen || !app?.viewDetail) {
    return;
  }

  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (app.currentVideoId === null || app.currentVideoId === undefined || String(app.currentVideoId) !== String(id)) {
        app.viewDetail(id).catch((err) => {
          console.error("Failed to load workbench video detail:", err);
        });
      } else {
        app.showScreen('workbench');
      }
    }
  } else if (to.name) {
    app.showScreen(to.name);
  }
});
