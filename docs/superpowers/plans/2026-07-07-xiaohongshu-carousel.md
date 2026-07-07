# Xiaohongshu Carousel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create a modular, beautifully styled `ImageCarousel.vue` component to display multiple consecutive images in a Xiaohongshu-style slider with navigation buttons, counters, and bottom dot indicators.

**Architecture:** Build a clean Vue subcomponent that manages local state (`activeIndex`) and displays images centered using `object-fit: contain` within a bounded-height container. Integrates inside `ReadingPanel.vue`.

**Tech Stack:** Vue 3.5+, Vanilla CSS, Vitest.

## Global Constraints

- **Testing**: Use `pytest` for all python tests. Integration tests must use isolated databases.
- **Environment**: Use `uv` for dependency management and Python 3.12 for execution.
- **CI**: GitHub Actions workflow (`tests.yml`) must remain passing.

---

### Task 1: Create `ImageCarousel.vue` Component and Styles

**Files:**
- Create: `frontend/src/components/ImageCarousel.vue`
- Modify: `frontend/src/style.css`
- Create: `frontend/src/components/__tests__/ImageCarousel.spec.js`

**Interfaces:**
- Produces: `ImageCarousel` component accepting `srcs` (Array of Strings) prop.

- [ ] **Step 1: Write a failing unit test for `ImageCarousel` component**
  Create `frontend/src/components/__tests__/ImageCarousel.spec.js` containing:
  ```javascript
  import { describe, it, expect } from "vitest";
  import { mount } from "@vue/test-utils";
  import ImageCarousel from "../ImageCarousel.vue";

  describe("ImageCarousel.vue", () => {
    it("renders single image cleanly without controls", () => {
      const wrapper = mount(ImageCarousel, {
        props: {
          srcs: ["/img1.jpg"]
        }
      });
      expect(wrapper.find(".vs-carousel-container").exists()).toBe(true);
      expect(wrapper.find(".vs-carousel-img").attributes("src")).toBe("/img1.jpg");
      expect(wrapper.find(".vs-carousel-btn").exists()).toBe(false);
      expect(wrapper.find(".vs-carousel-badge").exists()).toBe(false);
      expect(wrapper.find(".vs-carousel-dots").exists()).toBe(false);
      wrapper.unmount();
    });

    it("renders multiple images with controls and page updates", async () => {
      const wrapper = mount(ImageCarousel, {
        props: {
          srcs: ["/img1.jpg", "/img2.jpg", "/img3.jpg"]
        }
      });
      expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 3");
      expect(wrapper.find(".vs-carousel-btn.right").exists()).toBe(true);
      expect(wrapper.find(".vs-carousel-btn.left").exists()).toBe(false); // first page hides left arrow

      // Click next
      await wrapper.find(".vs-carousel-btn.right").trigger("click");
      expect(wrapper.find(".vs-carousel-badge").text()).toBe("2 / 3");
      expect(wrapper.find(".vs-carousel-btn.left").exists()).toBe(true);

      // Verify dots
      const dots = wrapper.findAll(".vs-carousel-dot");
      expect(dots).toHaveLength(3);
      expect(dots[1].classes()).toContain("active");

      wrapper.unmount();
    });
  });
  ```

- [ ] **Step 2: Run test to verify it fails**
  Run: `npx vitest run frontend/src/components/__tests__/ImageCarousel.spec.js`
  Expected: FAIL with "Cannot find module '../ImageCarousel.vue'"

- [ ] **Step 3: Add CSS styles to style.css**
  Append the following classes at the end of `frontend/src/style.css`:
  ```css
  /* ========================================== */
  /* Xiaohongshu Image Carousel Styles         */
  /* ========================================== */

  .vs-carousel-container {
    position: relative;
    width: 100%;
    max-width: 100%;
    height: 440px;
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

  .vs-carousel-img {
    max-width: 100%;
    max-height: 100%;
    width: auto;
    height: auto;
    object-fit: contain;
    transition: opacity 0.2s ease-in-out;
  }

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

  .vs-carousel-btn {
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    background: rgba(255, 255, 255, 0.85);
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
    background: rgba(30, 32, 40, 0.85);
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

- [ ] **Step 4: Create `frontend/src/components/ImageCarousel.vue`**
  Write the following content:
  ```html
  <script setup>
  import { ref, computed } from "vue";

  const props = defineProps({
    srcs: {
      type: Array,
      required: true
    }
  });

  const activeIndex = ref(0);

  const hasMultiple = computed(() => props.srcs.length > 1);
  const currentSrc = computed(() => props.srcs[activeIndex.value] || "");

  function prev() {
    if (activeIndex.value > 0) {
      activeIndex.value--;
    }
  }

  function next() {
    if (activeIndex.value < props.srcs.length - 1) {
      activeIndex.value++;
    }
  }

  function setIndex(idx) {
    if (idx >= 0 && idx < props.srcs.length) {
      activeIndex.value = idx;
    }
  }
  </script>

  <template>
    <div class="vs-carousel-container">
      <!-- Upper Right Corner Page Badge -->
      <div v-if="hasMultiple" class="vs-carousel-badge">
        {{ activeIndex + 1 }} / {{ srcs.length }}
      </div>

      <!-- Main Image Display -->
      <img
        :src="currentSrc"
        loading="lazy"
        referrerpolicy="no-referrer"
        class="vs-carousel-img"
        alt="Image Carousel"
      />

      <!-- Navigation Arrows -->
      <button
        v-if="hasMultiple && activeIndex > 0"
        type="button"
        class="vs-carousel-btn left"
        @click="prev"
        aria-label="Previous image"
      >
        <span class="material-symbols-outlined">chevron_left</span>
      </button>

      <button
        v-if="hasMultiple && activeIndex < srcs.length - 1"
        type="button"
        class="vs-carousel-btn right"
        @click="next"
        aria-label="Next image"
      >
        <span class="material-symbols-outlined">chevron_right</span>
      </button>

      <!-- Bottom Pagination Dots -->
      <div v-if="hasMultiple" class="vs-carousel-dots">
        <span
          v-for="(src, idx) in srcs"
          :key="idx"
          class="vs-carousel-dot"
          :class="{ active: idx === activeIndex }"
          @click="setIndex(idx)"
        ></span>
      </div>
    </div>
  </template>
  ```

- [ ] **Step 5: Run tests and verify they pass**
  Run: `npx vitest run frontend/src/components/__tests__/ImageCarousel.spec.js`
  Expected: PASS

- [ ] **Step 6: Commit**
  Run:
  ```bash
  git add frontend/src/style.css frontend/src/components/ImageCarousel.vue frontend/src/components/__tests__/ImageCarousel.spec.js
  git commit -m "feat: add ImageCarousel component and styling"
  ```

---

### Task 2: Integrate `ImageCarousel` into `ReadingPanel.vue`

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: `ImageCarousel` component from `frontend/src/components/ImageCarousel.vue`.

- [ ] **Step 1: Write a failing test in ReadingPanel.spec.js asserting ImageCarousel usage**
  Open `frontend/src/components/__tests__/ReadingPanel.spec.js`, import `ImageCarousel`, and add a test case:
  ```javascript
  import ImageCarousel from "../ImageCarousel.vue";
  // Add this inside describe block:
  it("mounts ImageCarousel for carousel blocks", () => {
    const transcript = {
      blocks: [
        { type: "image", src: "/img1.jpg" },
        { type: "image", src: "/img2.jpg" }
      ]
    };
    const wrapper = mount(ReadingPanel, {
      props: {
        transcript,
        activeTab: "reading"
      }
    });
    expect(wrapper.findComponent(ImageCarousel).exists()).toBe(true);
    expect(wrapper.findComponent(ImageCarousel).props("srcs")).toEqual(["/img1.jpg", "/img2.jpg"]);
    wrapper.unmount();
  });
  ```

- [ ] **Step 2: Run test to verify it fails**
  Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
  Expected: FAIL because `ImageCarousel` is not imported or used in `ReadingPanel.vue`.

- [ ] **Step 3: Modify `frontend/src/components/ReadingPanel.vue` to use the carousel**
  Under script tag (around line 7), add the import:
  ```javascript
  import ImageCarousel from "./ImageCarousel.vue";
  ```
  Replace lines 191-193 in `frontend/src/components/ReadingPanel.vue`:
  ```html
        <div v-if="item.kind === 'carousel'" class="vs-image-carousel">
          <img v-for="(src, j) in item.srcs" :key="j" :src="src" loading="lazy" referrerpolicy="no-referrer" />
        </div>
  ```
  with:
  ```html
        <ImageCarousel v-if="item.kind === 'carousel'" :srcs="item.srcs" />
  ```

- [ ] **Step 4: Run tests to verify they pass**
  Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
  Expected: PASS

- [ ] **Step 5: Commit**
  Run:
  ```bash
  git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
  git commit -m "feat: integrate ImageCarousel in ReadingPanel"
  ```

---

### Task 3: Rebuild and Final Verification

**Files:**
- None (Build & verify only)

- [ ] **Step 1: Build the frontend bundle**
  Run: `npm run build`
  Expected: Success, built bundle is saved in `web/static/` folder.

- [ ] **Step 2: Run the full test suites**
  Run: `./run_tests.sh && npm run test`
  Expected: PASS (all python and vitest tests pass).

- [ ] **Step 3: Stage and Commit the built assets**
  Run:
  ```bash
  git add web/static/
  git commit -m "build: rebuild frontend static assets for ImageCarousel"
  ```
