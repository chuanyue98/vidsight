# Spec: Xiaohongshu Carousel Design

## 1. Background & Goals
Currently, when displaying content from Xiaohongshu (or any platform with multiple consecutive images), Vidsight renders these images vertically down the reading panel. Because the images have no maximum height bounds, they appear excessively large, making the article difficult to read and resulting in a poor user experience (UX).

The goal of this enhancement is to implement a modular, responsive **Xiaohongshu-style Image Carousel** component:
- Limit the maximum height of the image display area to keep the layout compact and uniform.
- Group consecutive images into a single carousel container.
- Implement previous/next navigation buttons that overlay on the left/right sides.
- Display a page counter badge (e.g. `1 / 5`) at the top-right corner.
- Display dot indicators centered at the bottom of the container.
- Support smooth transitions between images.
- Keep the component structure clean and modular.

## 2. Component Design

### 2.1. Reusable Component: `ImageCarousel.vue`
We will create a new Vue component `frontend/src/components/ImageCarousel.vue` that receives the list of image sources:

- **Props**:
  - `srcs`: `Array` of `String` (required), representing the image URLs.
- **Local State**:
  - `activeIndex`: `ref(0)` (tracks the active image index).
- **Computed Properties**:
  - `hasMultiple`: `computed(() => srcs.length > 1)`
  - `currentSrc`: `computed(() => srcs[activeIndex.value])`
- **Methods**:
  - `prev()`: decrements `activeIndex.value` (clamped to `>= 0`).
  - `next()`: increments `activeIndex.value` (clamped to `< srcs.length`).
  - `setIndex(idx)`: sets `activeIndex.value` to `idx`.

### 2.2. Style Classes & Layout (CSS)
We will add new styling classes to `frontend/src/style.css` to govern the carousel look and feel:

```css
/* Image Carousel Container */
.vs-carousel-container {
  position: relative;
  width: 100%;
  max-width: 100%;
  height: 400px;
  background: var(--ink-2);
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 16px 0;
  user-select: none;
}

/* Image styling */
.vs-carousel-img {
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
  object-fit: contain;
  transition: opacity 0.2s ease-in-out;
}

/* Page Indicator Badge (Top Right) */
.vs-carousel-badge {
  position: absolute;
  top: 12px;
  right: 12px;
  background: rgba(11, 13, 17, 0.65);
  backdrop-filter: blur(4px);
  color: #ffffff;
  padding: 4px 8px;
  border-radius: 20px;
  font-size: 11px;
  font-family: var(--font-mono);
  font-weight: 500;
  pointer-events: none;
  z-index: 2;
}

/* Navigation Arrow Buttons */
.vs-carousel-btn {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  background: rgba(255, 255, 255, 0.75);
  backdrop-filter: blur(4px);
  color: var(--ink-6);
  border: 1px solid rgba(0, 0, 0, 0.05);
  border-radius: 50%;
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  z-index: 2;
  transition: background 0.2s, transform 0.2s, opacity 0.2s;
  box-shadow: var(--sh-1);
}

.theme-dark .vs-carousel-btn {
  background: rgba(30, 32, 40, 0.75);
  color: var(--fg);
}

.vs-carousel-btn:hover {
  background: #ffffff;
  transform: translateY(-50%) scale(1.05);
}

.theme-dark .vs-carousel-btn:hover {
  background: var(--ink-3);
}

.vs-carousel-btn.left {
  left: 12px;
}

.vs-carousel-btn.right {
  right: 12px;
}

/* Bottom Pagination Dots */
.vs-carousel-dots {
  position: absolute;
  bottom: 12px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  gap: 6px;
  z-index: 2;
}

.vs-carousel-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.4);
  cursor: pointer;
  transition: background 0.2s, transform 0.2s;
}

.vs-carousel-dot.active {
  background: var(--accent);
  transform: scale(1.2);
}
```

## 3. Integration Plan
- In [ReadingPanel.vue](file:///home/cy/github/chuanyue98/vidsight/frontend/src/components/ReadingPanel.vue), we will import `ImageCarousel.vue`.
- Replace the legacy plain rendering of carousel images with the new `<ImageCarousel>` tag:
```html
<!-- Replace this: -->
<div v-if="item.kind === 'carousel'" class="vs-image-carousel">
  <img v-for="(src, j) in item.srcs" :key="j" :src="src" loading="lazy" referrerpolicy="no-referrer" />
</div>

<!-- With this: -->
<ImageCarousel v-if="item.kind === 'carousel'" :srcs="item.srcs" />
```

## 4. Verification & Testing Plan
1. **Visual Look & Feel**: Ensure that posts containing multiple images are displayed inside a bounded-height carousel container, and centered nicely without distortion.
2. **Carousel Interaction**: Click the left/right arrow buttons and bottom dots to verify switching images. Verify that the top-right counter updates (e.g. `2 / 5`).
3. **Single Image**: Verify that a post with only 1 image renders cleanly inside the container without showing arrows, dots, or the page badge.
4. **Unit Testing**: Add a dedicated Vitest unit test suite `frontend/src/components/__tests__/ImageCarousel.spec.js` to assert:
   - Renders a single image without controls.
   - Renders multiple images with navigation buttons, badge, and dots.
   - Clicking next/prev switches activeIndex.
   - Bound clamping (cannot go past bounds).
5. **Existing Test Preservation**: Verify that the entire frontend and backend test suites pass.
