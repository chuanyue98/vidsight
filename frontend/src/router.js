import { createRouter, createWebHashHistory } from 'vue-router';
import { notify } from './lib/ui.js';
import { useAppStore } from './stores/app.js';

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
  const store = useAppStore();
  // 进入设置页时清理残留的 dirty 标记（来自上次访问后的未保存改动），
  // 避免什么都不改就弹"未保存配置"的确认框。
  if (to.name === "settings") {
    store.settingsDirty = false;
  } else if (store.settingsDirty) {
    if (!confirm("有未保存的配置更改，确定要离开吗？")) {
      return false;
    }
    store.settingsDirty = false;
  }
  if (to.name === 'workbench' && store.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(store.proofreadingTargetId)) {
      notify("AI 字幕校对进行中，请稍候再切换", "info");
      return false;
    }
  }
});

// Sync router transitions to App.vue's screen state
router.afterEach((to) => {
  const store = useAppStore();
  if (!store.activeScreen || !store.viewDetail) return;
  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (store.currentVideoId === null || String(store.currentVideoId) !== String(id)) {
        store.viewDetail(id).catch((err) => {
          console.error('Failed to load workbench video detail:', err);
        });
      } else {
        store.showScreen('workbench');
      }
    }
  } else if (to.name) {
    store.showScreen(to.name);
  }
});
