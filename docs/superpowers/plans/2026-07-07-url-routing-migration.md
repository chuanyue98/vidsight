# URL Routing Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement Hash-based URL routing using `vue-router` in Vidsight to enable browser history navigation, deep linking, and screen synchronization.

**Architecture:** A hybrid synchronization state machine that overlays `vue-router`'s Hash history on top of the existing static single-page structure. Router navigation changes trigger the legacy display callbacks (`showScreen` / `viewDetail`), and legacy screen transitions update the active URL route.

**Tech Stack:** Vue 3.5+, Vue Router 4+, Vitest (for frontend unit tests), Pytest (for python tests).

## Global Constraints

- **Testing**: Use `pytest` for all python tests. Integration tests must use isolated databases.
- **Environment**: Use `uv` for dependency management and Python 3.12 for execution.
- **CI**: GitHub Actions workflow (`tests.yml`) must remain passing.

---

### Task 1: Install `vue-router` and Create Router Module

**Files:**
- Create: `frontend/src/router.js`
- Create: `frontend/src/__tests__/router.spec.js`

**Interfaces:**
- Produces: `router` instance from `frontend/src/router.js` with routes `home`, `library`, `processing`, and `workbench`.

- [ ] **Step 1: Write a failing unit test for the router existence**
  Create `frontend/src/__tests__/router.spec.js` containing:
  ```javascript
  import { describe, it, expect } from "vitest";
  import { router } from "../router.js";

  describe("Router Module", () => {
    it("exports a configured vue-router instance", () => {
      expect(router).toBeDefined();
      expect(router.hasRoute("home")).toBe(true);
      expect(router.hasRoute("library")).toBe(true);
      expect(router.hasRoute("processing")).toBe(true);
      expect(router.hasRoute("workbench")).toBe(true);
    });
  });
  ```

- [ ] **Step 2: Run test to verify it fails**
  Run: `npm run test` or `npx vitest run frontend/src/__tests__/router.spec.js`
  Expected: FAIL with "Cannot find module '../router.js'"

- [ ] **Step 3: Install `vue-router` dependency**
  Run: `npm install vue-router@4`
  Expected: Success, `package.json` gets updated.

- [ ] **Step 4: Create the router implementation**
  Create `frontend/src/router.js` containing:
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

- [ ] **Step 5: Run tests to verify they pass**
  Run: `npx vitest run frontend/src/__tests__/router.spec.js`
  Expected: PASS

- [ ] **Step 6: Commit**
  Run:
  ```bash
  git add package.json package-lock.json frontend/src/router.js frontend/src/__tests__/router.spec.js
  git commit -m "feat: install vue-router and define router.js with routes"
  ```

---

### Task 2: Integrate Router into Main Vue Application Entrypoint

**Files:**
- Modify: `frontend/src/main.js`
- Modify: `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Consumes: `router` from `frontend/src/router.js`
- Produces: Router instance registered on the mounted app, and global `window.__vidsightRouter` defined.

- [ ] **Step 1: Write a failing test for router registration in App**
  Open `frontend/src/__tests__/App.spec.js` and add a new test case:
  ```javascript
  it("registers router and exposes global router instance", () => {
    expect(window.__vidsightRouter).toBeDefined();
  });
  ```
  Wait, this would pass if run in a clean window, but since `main.js` isn't imported in `App.spec.js`, we can mock it or check registration.
  Let's add the test to `App.spec.js` to ensure the mounted app has `$router`:
  ```javascript
  import { router } from "../router.js";
  // Add this inside describe:
  it("can mount with the router", () => {
    const wrapper = mount(App, {
      global: {
        plugins: [router]
      }
    });
    expect(wrapper.vm.$route).toBeDefined();
    wrapper.unmount();
  });
  ```

- [ ] **Step 2: Run tests to verify App.spec.js passes with plugin setup**
  Run: `npx vitest run frontend/src/__tests__/App.spec.js`
  Expected: PASS/FAIL (some might pass, new one might pass too if config is provided).

- [ ] **Step 3: Modify `frontend/src/main.js` to use the router**
  Replace `frontend/src/main.js` with:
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

- [ ] **Step 4: Update all existing App tests to use the router plugin during mount**
  Modify `frontend/src/__tests__/App.spec.js` to automatically supply the router to all `mount(App)` calls.
  Under imports in `frontend/src/__tests__/App.spec.js`, add:
  ```javascript
  import { router } from "../router.js";
  ```
  Then update all `mount(App, { attachTo: document.body })` to:
  ```javascript
  const wrapper = mount(App, {
    attachTo: document.body,
    global: {
      plugins: [router]
    }
  });
  ```

- [ ] **Step 5: Run tests and verify they pass**
  Run: `npx vitest run frontend/src/__tests__/App.spec.js`
  Expected: PASS

- [ ] **Step 6: Commit**
  Run:
  ```bash
  git add frontend/src/main.js frontend/src/__tests__/App.spec.js
  git commit -m "feat: register vue-router in main.js and update App tests"
  ```

---

### Task 3: Bridge legacy-app.js Navigation with the Router

**Files:**
- Modify: `frontend/src/legacy-app.js`

**Interfaces:**
- Consumes: `window.__vidsightRouter`
- Produces: `window.currentVideoId` getter/setter, updated `showScreen`, `viewDetail`, and route-based recovery in `initApp`.

- [ ] **Step 1: Expose `currentVideoId` to window**
  In `frontend/src/legacy-app.js`, add at the end of the file (e.g. around line 824):
  ```javascript
  Object.defineProperty(window, "currentVideoId", {
    get: () => currentVideoId,
    set: (val) => { currentVideoId = val; }
  });
  ```

- [ ] **Step 2: Update `showScreen` to push navigation**
  Modify `showScreen` function at line 43 in `frontend/src/legacy-app.js` to update the router URL:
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

- [ ] **Step 3: Update `viewDetail` to push workbench navigation**
  Modify `viewDetail` function in `frontend/src/legacy-app.js` to update the router URL with the target ID:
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

- [ ] **Step 4: Update `initApp()` to recover screen from active route**
  In `frontend/src/legacy-app.js`, locate `showScreen('home');` near the end of `initApp()` (around line 801), and replace it with:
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

- [ ] **Step 5: Run tests and verify they pass**
  Run: `npm run test`
  Expected: PASS

- [ ] **Step 6: Commit**
  Run:
  ```bash
  git add frontend/src/legacy-app.js
  git commit -m "feat: bridge legacy-app showScreen and viewDetail with the router"
  ```

---

### Task 4: Rebuild and Final Verification

**Files:**
- None (Compile & manual test)

- [ ] **Step 1: Build the frontend bundle**
  Run: `npm run build`
  Expected: Success, frontend is built and copied/compiled into `web/static/` directory.

- [ ] **Step 2: Run backend/frontend servers in background**
  Run: `./serve` in background.
  Wait for startup.

- [ ] **Step 3: Perform verification steps**
  - Open `http://127.0.0.1:8000/`.
  - Navigate to Library. Verify URL changes to `http://127.0.0.1:8000/#/library`.
  - Click a record to open Workbench. Verify URL changes to `http://127.0.0.1:8000/#/workbench/<id>`.
  - Reload the page at `http://127.0.0.1:8000/#/workbench/<id>` and verify it loads the detail page directly.
  - Click browser back button. Verify it goes back to Library and shows the library screen.
  - Click browser forward button. Verify it goes back to Workbench.

- [ ] **Step 4: Commit and finalize**
  Run:
  ```bash
  git add web/static/
  git commit -m "build: rebuild frontend assets for URL routing"
  ```
