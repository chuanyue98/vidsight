import { createRouter, createWebHashHistory } from 'vue-router';

// Vue Router is used primarily as a URL synchronizer for the legacy multi-screen layout.
// The actual screen DOM elements are statically present in the page and toggled by legacy-app.js.
// Component templates are empty render functions to avoid runtime compilation warnings in production builds.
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
  // Prevent switching workbench video if proofreading is in progress
  if (to.name === 'workbench' && window.__vidsightApp?.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(window.__vidsightApp.proofreadingVideoId)) {
      if (window.notify) {
        window.notify("AI 字幕校对进行中，请稍候再切换", "info");
      }
      return false; // Aborts the navigation and keeps the current URL
    }
  }
});

// Sync router transitions to legacy UI DOM screens
router.afterEach((to) => {
  if (!window.showScreen || !window.viewDetail) {
    return;
  }
  
  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (window.currentVideoId === null || window.currentVideoId === undefined || String(window.currentVideoId) !== String(id)) {
        window.viewDetail(id).catch((err) => {
          console.error("Failed to load workbench video detail:", err);
        });
      } else {
        // Video is already loaded, ensure the workbench screen is displayed
        window.showScreen('workbench');
      }
    }
  } else if (to.name) {
    window.showScreen(to.name);
  }
});

