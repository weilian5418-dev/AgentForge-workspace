<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useElementSize, useMediaQuery } from '@vueuse/core'

const props = withDefaults(defineProps<{
  leftWidth?: number
}>(), { leftWidth: 602 })

const panel = defineModel<string>('panel', { default: 'conversation' })

const MIN_LEFT = 320
const MIN_RIGHT = 420

const width = ref(props.leftWidth)
const host = ref<HTMLElement | null>(null)
const { width: hostWidth } = useElementSize(host)
/* 1024–1279 already collapses rails; switch to single work-surface tabs here too. */
const narrow = useMediaQuery('(max-width: 1279px)')

const maxLeft = computed(() => {
  const available = hostWidth.value || 0
  if (available <= 0) return Math.max(props.leftWidth, MIN_LEFT)
  return Math.max(MIN_LEFT, available - MIN_RIGHT)
})

const minLeft = computed(() => MIN_LEFT)

function clamp(raw: number) {
  return Math.max(minLeft.value, Math.min(raw, maxLeft.value))
}

const basis = computed(() => clamp(width.value))

watch(maxLeft, value => {
  if (width.value > value) width.value = value
})

watch(() => props.leftWidth, value => {
  width.value = clamp(value)
})

function startResize(event: PointerEvent) {
  if (narrow.value || !host.value) return
  const element = event.currentTarget as HTMLElement
  element.setPointerCapture(event.pointerId)
  const rect = host.value.getBoundingClientRect()
  const move = (next: PointerEvent) => {
    width.value = clamp(next.clientX - rect.left)
  }
  const stop = () => {
    element.removeEventListener('pointermove', move)
    element.removeEventListener('pointerup', stop)
    element.removeEventListener('pointercancel', stop)
  }
  element.addEventListener('pointermove', move)
  element.addEventListener('pointerup', stop)
  element.addEventListener('pointercancel', stop)
}

function nudge(delta: number) {
  width.value = clamp(width.value + delta)
}
</script>

<template>
  <div ref="host" class="af-workspace-split" :data-panel="panel">
    <nav v-if="narrow" class="af-pane-switch" aria-label="工作面切换">
      <button type="button" :data-active="panel === 'conversation'" @click="panel = 'conversation'">对话与计划</button>
      <button type="button" :data-active="panel === 'workbench'" @click="panel = 'workbench'">执行与产物</button>
    </nav>
    <div v-show="!narrow || panel === 'conversation'" class="af-split-left af-pane" :style="{ flexBasis: `${basis}px` }">
      <slot name="left" />
    </div>
    <div
      v-if="!narrow"
      class="af-split-handle"
      role="separator"
      aria-label="调整对话宽度"
      aria-orientation="vertical"
      tabindex="0"
      :aria-valuenow="Math.round(basis)"
      :aria-valuemin="minLeft"
      :aria-valuemax="Math.round(maxLeft)"
      @pointerdown="startResize"
      @keydown.left.prevent="nudge(-20)"
      @keydown.right.prevent="nudge(20)"
    />
    <div v-show="!narrow || panel === 'workbench'" class="af-split-right af-pane">
      <slot name="right" />
    </div>
  </div>
</template>

<style scoped>
.af-workspace-split {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
.af-split-left {
  flex: 0 0 auto;
  align-self: stretch;
  min-width: 0;
  max-width: 70%;
  min-height: 0;
  border-right: 1px solid var(--af-border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.af-split-handle {
  width: 0;
  position: relative;
  z-index: 3;
  cursor: col-resize;
  touch-action: none;
}
.af-split-handle::before {
  content: '';
  position: absolute;
  top: 48%;
  left: -4px;
  width: 8px;
  height: 36px;
  border: 1px solid var(--af-border);
  border-radius: 4px;
  background: var(--af-surface);
}
.af-split-handle::after {
  content: '';
  position: absolute;
  left: -4px;
  top: 0;
  bottom: 0;
  width: 8px;
}
.af-pane-switch {
  display: flex;
  padding: 8px 16px;
  gap: 8px;
  border-bottom: 1px solid var(--af-border);
  background: var(--af-surface);
}
.af-pane-switch button {
  flex: 1;
  min-height: 44px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--af-text-secondary);
  font-size: 16px;
}
.af-pane-switch button[data-active='true'] {
  background: var(--af-selected);
  color: var(--af-accent-ink);
}
@media (max-width: 1279px) {
  .af-workspace-split { display: grid; grid-template-rows: auto minmax(0, 1fr); }
  .af-workspace-split .af-split-left { min-width: 0; max-width: none; border: 0; }
  .af-split-right { overflow: auto; }
}
.af-split-right {
  flex: 1;
  min-width: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
}
</style>
