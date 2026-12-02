<script setup lang="ts">
defineProps<{ label: string; hint?: string; htmlFor?: string }>()
</script>

<template>
  <label class="af-field" :for="htmlFor">
    <span class="af-field-label">{{ label }}</span>
    <slot />
    <span v-if="hint" class="af-field-hint">{{ hint }}</span>
  </label>
</template>

<style scoped>
.af-field { display: flex; flex-direction: column; gap: 8px; }
.af-field-label {
  font-size: var(--af-font-meta-size);
  line-height: var(--af-font-meta-line);
  font-weight: 500;
  color: var(--af-text);
}
.af-field-hint {
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
  color: var(--af-text-muted);
}
.af-field :deep(input),
.af-field :deep(textarea),
.af-field :deep(select) {
  height: var(--af-field-height);
  border: 1px solid var(--af-border);
  border-radius: var(--af-radius);
  padding: 0 14px;
  background: var(--af-surface);
  color: var(--af-text);
  font-size: var(--af-font-body-size);
  line-height: var(--af-font-body-line);
}
.af-field :deep(textarea) {
  height: auto;
  min-height: 112px;
  padding: 12px 14px;
  resize: vertical;
}
</style>
