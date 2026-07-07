# Task 3 Report: Bridge legacy-app.js Navigation with the Router

## What was implemented
1. **Global `currentVideoId` Exposure**: Exposed the `currentVideoId` file variable on `window` using `Object.defineProperty` (getter/setter) at the end of `frontend/src/legacy-app.js`.
2. **Router Sync in `showScreen`**: Updated the `showScreen(name)` function in `frontend/src/legacy-app.js` to push navigation to `window.__vidsightRouter` if the current route name differs from the requested screen name. Added `activeScreen` guard to prevent duplicate executions (e.g. `loadLibrary()`).
3. **Router Sync in `viewDetail`**: Updated the `viewDetail(id)` function in `frontend/src/legacy-app.js` to push navigation to `window.__vidsightRouter` (workbench route with ID param) if not already matching. Added `currentlyLoadingId` guard to prevent duplicate fetching/network requests due to router sync loops.
4. **Prefer DB ID**: Modified `currentVideoId` assignment in `renderWorkbench` to prefer `video.id` over `video.bvid`, keeping it aligned with the route parameter ID.
5. **Startup Recovery**: Modified `initApp` in `frontend/src/legacy-app.js` to restore the active screen and detail view from the current route on startup.
6. **Async Race Condition Protection**: Added a robust route-based check after `getAnalysisDetail(id)` inside `viewDetail(id)`. By checking that the current active route is still the workbench route and matches the requested video ID, this discards stale asynchronous fetches if the user quickly navigates to another video or entirely navigates away from the workbench.

## What was tested and test results
1. **Frontend Tests**: Executed `npm run test` (Vitest test suite). Added a new integration test to `router.spec.js` checking that the guarded `viewDetail` function does not trigger duplicate calls during router sync. All 69 frontend tests pass.
2. **Backend Tests**: Executed `./run_tests.sh`. All 173 Python backend tests pass.

## Files changed
- [legacy-app.js](file:///home/cy/github/chuanyue98/vidsight/frontend/src/legacy-app.js)
- [router.spec.js](file:///home/cy/github/chuanyue98/vidsight/frontend/src/__tests__/router.spec.js)

## Self-review findings
- The `activeScreen` and `currentlyLoadingId` guards are essential to prevent double execution and double API requests when transitioning between legacy-app.js UI triggers and router hooks. Without these guards, every navigation triggered by legacy code causes the router to re-trigger the legacy code, running API requests twice.
- Preferring `video.id` (database row ID) over `video.bvid` for `currentVideoId` prevents routing comparison failures.
- Checking route state after the asynchronous details fetch resolves ensures that if multiple requests are in-flight or if the user navigated away to another page (like the Library), stale fetches are discarded and the UI does not incorrectly yank the user back to the workbench.

## Issues or concerns
- None.
