<script setup>
// Global empty-state presentational component — single source of truth for
// the "no data" / "no match" pattern across screens. Screens pass an icon,
// a title, an optional supporting line, and put any action controls in the
// `actions` slot. Replaces ad-hoc empty divs so presentation stays consistent.
defineProps({
  icon: { type: String, default: "inbox" },
  title: { type: String, default: "" },
  message: { type: String, default: "" },
});
</script>

<template>
  <div class="vs-empty">
    <span class="material-symbols-outlined vs-empty-icon">{{ icon }}</span>
    <p class="vs-empty-title">
      {{ title }}
    </p>
    <p
      v-if="message"
      class="vs-empty-message"
    >
      {{ message }}
    </p>
    <div
      v-if="$slots.actions"
      class="vs-empty-actions"
    >
      <slot name="actions" />
    </div>
  </div>
</template>