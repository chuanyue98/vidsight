# Spec: URL Routing Migration Design

## 1. Background & Goals
Currently, Vidsight is a Single Page Application (SPA) that manages page visibility by toggling the `.hidden` class on different `<section>` elements via vanilla JavaScript DOM manipulation (`legacy-app.js`). Consequently, the browser's URL remains fixed at `http://127.0.0.1:5173/` or `http://127.0.0.1:8000/` regardless of which screen the user is viewing. 

The goal of this migration is to implement **Hash-based routing** using `vue-router` so that:
- Every screen (`home`, `library`, `processing`, and `workbench`) maps to a distinct URL hash (e.g., `#/library`, `#/workbench/:id`).
- Browser history navigation (back and forward) works seamlessly.
- Deep linking is supported (e.g., refreshing or loading a workbench URL direct loads the detail view).
- The hybrid nature of the codebase (Vue + legacy vanilla DOM manipulation in `legacy-app.js`) remains completely compatible and unbroken.

## 2. Architectural Design

### 2.1. Routing Mode
We use **Hash History** (`createWebHashHistory`) for two major reasons:
1. It is purely client-side, requiring no changes to the FastAPI backend routing (which serves `index.html` at the root and static files under `/static`).
2. It functions identically during frontend development (`npm run dev`) and production (`./serve`).

### 2.2. Hybrid Router-DOM Sync State Machine
To avoid destroying and recreating DOM nodes (which would break event listeners attached once by `legacy-app.js` during load), we keep all screens statically mounted as they are today. We use `vue-router` to drive the URL state, and sync the route change to the legacy display toggles.

```mermaid
graph TD
    A[URL Hash Changed / Navigation] --> B{Router Matches Name?}
    B -->|home| C[window.showScreen 'home']
    B -->|library| D[window.showScreen 'library']
    B -->|processing| E[window.showScreen 'processing']
    B -->|workbench| F[Load video details via window.viewDetail id]
    
    G[User Interaction: Click History/Library Card] --> H[window.viewDetail id]
    H --> I[router.push /workbench/id]
    
    J[User Interaction: Click Sidebar Links] --> K[window.showScreen name]
    K --> L[router.push /name]
```

## 3. Implementation Details

### 3.1. New Router Configuration (`frontend/src/router.js`)
We will define empty/placeholder router component targets and rely on the `afterEach` navigation guard to trigger state synchronization with the legacy script:

```javascript
import { createRouter, createWebHashHistory } from 'vue-router';

const routes = [
  {
    path: '/',
    name: 'home',
    component: { template: '<div></div>' }
  },
  {
    path: '/library',
    name: 'library',
    component: { template: '<div></div>' }
  },
  {
    path: '/processing',
    name: 'processing',
    component: { template: '<div></div>' }
  },
  {
    path: '/workbench/:id',
    name: 'workbench',
    component: { template: '<div></div>' }
  }
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes
});

router.afterEach(async (to) => {
  if (!window.showScreen || !window.viewDetail) {
    return;
  }
  
  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id && window.currentVideoId !== id) {
      await window.viewDetail(id);
    }
  } else {
    window.showScreen(to.name);
  }
});
```

### 3.2. Entry Point Updates (`frontend/src/main.js`)
Register `vue-router` on the Vue app, and publish the router instance globally on `window`:

```javascript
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
```

### 3.3. Legacy Bridge Updates (`frontend/src/legacy-app.js`)

#### Exposing Current Video ID
We bind `currentVideoId` to `window.currentVideoId` to prevent recursive re-fetching when the router triggers navigation:
```javascript
Object.defineProperty(window, "currentVideoId", {
  get: () => currentVideoId,
  set: (val) => { currentVideoId = val; }
});
```

#### Modifying `showScreen(name)`
Ensure screen switches push routes if different:
```javascript
const showScreen = (name) => {
  debugLog("[View] Switching to:", name);
  const currentRoute = window.__vidsightRouter?.currentRoute.value;
  if (currentRoute && currentRoute.name !== name) {
    window.__vidsightRouter.push({ name });
  }

  ['home', 'processing', 'workbench', 'library'].forEach(s => {
    const el = $(`screen-${s}`);
    if (el) el.classList.toggle('hidden', s !== name);
  });
  $("btn-sidebar-lib")?.classList.toggle("active", name === "library");
  $("btn-sidebar-settings")?.classList.remove("active");
  if (name === 'home') loadLibrary();
  if (name === 'library') libraryBridge.refreshTick++;
};
```

#### Modifying `viewDetail(id)`
Ensure record details push workbench routes if different:
```javascript
async function viewDetail(id) {
    if (window.__vidsightApp?.isProofreading && id !== window.__vidsightApp?.proofreadingVideoId) {
        notify("AI 字幕校对进行中，请稍候再切换", "info");
        return;
    }
    const currentRoute = window.__vidsightRouter?.currentRoute.value;
    if (currentRoute && (currentRoute.name !== 'workbench' || currentRoute.params.id !== id)) {
        window.__vidsightRouter.push({ name: 'workbench', params: { id } });
    }
    try {
        debugLog("[Data] Fetching detail for:", id);
        const data = await getAnalysisDetail(id);
        renderWorkbench(data);
        showScreen('workbench');
    } catch(e) {
        reportError("View detail failed:", e);
        notify("无法加载记录: " + e.message, "error");
    }
}
```

#### Initial Screen Recovery (`initApp()`)
At the end of `initApp`, inspect the active URL hash to recover the correct screen instead of defaulting to `home`:
```javascript
  const currentRoute = window.__vidsightRouter?.currentRoute.value;
  if (currentRoute && currentRoute.name === 'workbench' && currentRoute.params.id) {
    viewDetail(currentRoute.params.id);
  } else if (currentRoute && currentRoute.name && currentRoute.name !== 'home') {
    showScreen(currentRoute.name);
  } else {
    showScreen('home');
  }
```

## 4. Verification Plan
1. **Initial Page Load**: Verify that loading `http://127.0.0.1:5173/` redirects/defaults to `#` or matches `home` screen.
2. **Deep Linking**: Refresh at `#/library` and verify the library view shows up directly. Refresh at `#/workbench/1` and verify the workbench with record ID `1` fetches and renders.
3. **History Navigation**: Navigate `Home` -> `Library` -> `Detail` -> Back -> Forward, verifying that both URL and screens remain perfectly in sync.
4. **Build & Tests**: Verify `npm run build` succeeds and `npm run test` passes without failures.
