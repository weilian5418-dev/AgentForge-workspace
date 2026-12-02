<script setup lang="ts">
withDefaults(defineProps<{
  tone?: 'primary' | 'secondary' | 'ghost'
  size?: 'sm' | 'md' | 'lg'
  pending?: boolean
  disabled?: boolean
  type?: 'button' | 'submit' | 'reset'
}>(), { tone: 'secondary', size: 'md', pending: false, disabled: false, type: 'button' })
</script>

<template>
  <button
    :type="type"
    class="af-button"
    :data-tone="tone"
    :data-size="size"
    :disabled="disabled || pending"
    :aria-busy="pending"
  >
    <slot name="icon" />
    <slot />
  </button>
</template>

<style scoped>
.af-button {
  height: var(--af-control-height);
  padding-inline: 18px;
  border-radius: var(--af-radius);
  gap: 8px;
  font-size: var(--af-font-action-size);
  line-height: var(--af-font-action-line);
  font-weight: var(--af-font-action-weight);
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--af-border);
  background: var(--af-surface);
  color: var(--af-text);
}
.af-button[data-size='sm'] {
  height: var(--af-control-height-sm);
  padding-inline: 14px;
  font-size: var(--af-font-meta-size);
  line-height: var(--af-font-meta-line);
}
.af-button[data-size='lg'] {
  height: var(--af-control-height-lg);
  padding-inline: 22px;
}
.af-button[data-tone='primary'] {
  background: var(--af-button);
  color: #fff;
  border-color: var(--af-button);
}
.af-button[data-tone='ghost'] {
  background: transparent;
  border-color: transparent;
}
.af-button:disabled { opacity: 0.45; }
</style>
