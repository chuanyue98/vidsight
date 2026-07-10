<script setup>
import { ref, computed, watch } from "vue";

const props = defineProps({
  srcs: {
    type: Array,
    required: true
  }
});

const activeIndex = ref(0);
const imageError = ref(false);

const hasMultiple = computed(() => props.srcs.length > 1);
const currentSrc = computed(() => props.srcs[activeIndex.value] || "");

function prev() {
  if (activeIndex.value > 0) {
    activeIndex.value--;
    imageError.value = false;
  }
}

function next() {
  if (activeIndex.value < props.srcs.length - 1) {
    activeIndex.value++;
    imageError.value = false;
  }
}

function setIndex(idx) {
  if (idx >= 0 && idx < props.srcs.length) {
    activeIndex.value = idx;
    imageError.value = false;
  }
}

watch(() => props.srcs, () => {
  activeIndex.value = 0;
  imageError.value = false;
});

function onImageError() {
  imageError.value = true;
}
</script>

<template>
  <div
    v-if="srcs.length > 0"
    class="vs-carousel-container"
    tabindex="0"
    role="region"
    aria-roledescription="carousel"
    aria-label="Image gallery"
    @keydown.left.prevent="prev"
    @keydown.right.prevent="next"
  >
    <!-- Upper Right Corner Page Badge -->
    <div
      v-if="hasMultiple"
      class="vs-carousel-badge"
      aria-live="polite"
    >
      {{ activeIndex + 1 }} / {{ srcs.length }}
    </div>

    <!-- Main Image Display -->
    <Transition
      name="carousel-fade"
      mode="out-in"
    >
      <img
        v-if="!imageError"
        :key="'img-' + activeIndex"
        :src="currentSrc"
        loading="lazy"
        referrerpolicy="no-referrer"
        class="vs-carousel-img"
        :alt="`Carousel image ${activeIndex + 1} of ${srcs.length}`"
        @error="onImageError"
      >
      <div
        v-else
        :key="'error-' + activeIndex"
        role="alert"
        class="vs-carousel-error"
      >
        图片加载失败
      </div>
    </Transition>

    <!-- Navigation Arrows -->
    <button
      v-if="hasMultiple && activeIndex > 0"
      type="button"
      class="vs-carousel-btn left"
      aria-label="Previous image"
      @click="prev"
    >
      <span class="material-symbols-outlined">chevron_left</span>
    </button>

    <button
      v-if="hasMultiple && activeIndex < srcs.length - 1"
      type="button"
      class="vs-carousel-btn right"
      aria-label="Next image"
      @click="next"
    >
      <span class="material-symbols-outlined">chevron_right</span>
    </button>

    <!-- Bottom Pagination Dots -->
    <div
      v-if="hasMultiple"
      class="vs-carousel-dots"
      role="tablist"
      aria-label="Slides"
    >
      <button
        v-for="(src, idx) in srcs"
        :key="idx"
        type="button"
        class="vs-carousel-dot"
        :class="{ active: idx === activeIndex }"
        role="tab"
        :aria-selected="idx === activeIndex"
        :aria-label="`Go to slide ${idx + 1}`"
        tabindex="-1"
        @click="setIndex(idx)"
      />
    </div>
  </div>
</template>
