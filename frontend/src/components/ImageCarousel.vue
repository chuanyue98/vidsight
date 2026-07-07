<script setup>
import { ref, computed, watch } from "vue";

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

watch(() => props.srcs, (newSrcs) => {
  if (activeIndex.value >= newSrcs.length) {
    activeIndex.value = Math.max(0, newSrcs.length - 1);
  }
});
</script>

<template>
  <div
    v-if="srcs.length > 0"
    class="vs-carousel-container"
    tabindex="0"
    role="region"
    aria-roledescription="carousel"
    aria-label="Image gallery"
    @keydown.left="prev"
    @keydown.right="next"
  >
    <!-- Upper Right Corner Page Badge -->
    <div v-if="hasMultiple" class="vs-carousel-badge" aria-live="polite">
      {{ activeIndex + 1 }} / {{ srcs.length }}
    </div>

    <!-- Main Image Display -->
    <img
      :src="currentSrc"
      loading="lazy"
      referrerpolicy="no-referrer"
      class="vs-carousel-img"
      :alt="`Carousel image ${activeIndex + 1} of ${srcs.length}`"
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
    <div v-if="hasMultiple" class="vs-carousel-dots" role="tablist" aria-label="Slides">
      <button
        v-for="(src, idx) in srcs"
        :key="idx"
        type="button"
        class="vs-carousel-dot"
        :class="{ active: idx === activeIndex }"
        role="tab"
        :aria-selected="idx === activeIndex"
        :aria-label="`Go to slide ${idx + 1}`"
        @click="setIndex(idx)"
      ></button>
    </div>
  </div>
</template>
