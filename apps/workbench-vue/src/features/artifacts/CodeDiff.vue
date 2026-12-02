<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{
  original: string
  modified: string
  language?: string
}>()

const emit = defineEmits<{ ready: []; error: [message: string] }>()

const host = ref<HTMLElement | null>(null)
const loadError = ref('')
let dispose: (() => void) | undefined
let revision = 0
let destroyed = false
let sizeObserver: ResizeObserver | undefined
let announcedReady = false

function clearSizeObserver() {
  sizeObserver?.disconnect()
  sizeObserver = undefined
}

function announceReady() {
  if (announcedReady || destroyed) return
  announcedReady = true
  emit('ready')
}

function hasBox(el: HTMLElement) {
  return el.clientWidth > 8 && el.clientHeight > 8
}

async function waitForBox(el: HTMLElement, attempts = 45): Promise<boolean> {
  for (let i = 0; i < attempts; i++) {
    if (hasBox(el)) return true
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  }
  return false
}

function watchUntilVisible(el: HTMLElement, onVisible: () => void) {
  clearSizeObserver()
  if (hasBox(el)) {
    onVisible()
    return
  }
  // Hidden panels (narrow work-surface tabs) must not fail visual-ready.
  announceReady()
  sizeObserver = new ResizeObserver(() => {
    if (!hasBox(el)) return
    clearSizeObserver()
    onVisible()
  })
  sizeObserver.observe(el)
}

async function mountEditor(current: number) {
  if (!host.value || destroyed || current !== revision) return
  dispose?.()
  dispose = undefined
  loadError.value = ''
  try {
    const { mountDiff } = await import('./monaco')
    if (destroyed || current !== revision || !host.value) return
    const handle = mountDiff(host.value, props.original, props.modified, props.language ?? 'typescript')
    dispose = handle.dispose
    await handle.whenReady
    if (destroyed || current !== revision) return
    announceReady()
  } catch (error) {
    if (destroyed || current !== revision) return
    const message = error instanceof Error ? error.message : '代码差异编辑器加载失败'
    loadError.value = message
    emit('error', message)
  }
}

async function mount() {
  if (!host.value) return
  const current = ++revision
  announcedReady = false
  clearSizeObserver()
  dispose?.()
  dispose = undefined
  loadError.value = ''

  const visible = await waitForBox(host.value)
  if (destroyed || current !== revision || !host.value) return

  if (!visible) {
    watchUntilVisible(host.value, () => {
      if (destroyed || current !== revision) return
      announcedReady = false
      void mountEditor(current)
    })
    return
  }

  await mountEditor(current)
}

onMounted(() => { void mount() })
watch(() => [props.original, props.modified, props.language], () => { void mount() })
onBeforeUnmount(() => {
  destroyed = true
  revision++
  clearSizeObserver()
  dispose?.()
})
</script>

<template>
  <div class="af-code-diff-wrap" data-region="artifact">
    <div v-if="loadError" class="af-code-diff-error" role="alert">
      <strong>代码差异无法显示</strong>
      <p>{{ loadError }}</p>
    </div>
    <div ref="host" class="af-code-diff" :data-failed="Boolean(loadError)" />
  </div>
</template>

<style scoped>
.af-code-diff-wrap {
  height: 100%;
  min-height: 0;
  position: relative;
}
.af-code-diff {
  height: 100%;
  min-height: 160px;
  border-radius: 8px;
  overflow: hidden;
  background: var(--af-code);
}
.af-code-diff[data-failed='true'] {
  opacity: 0.35;
}
.af-code-diff-error {
  position: absolute;
  inset: 12px;
  z-index: 2;
  padding: 16px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--af-surface) 92%, transparent);
  color: var(--af-danger, #b42318);
  border: 1px solid var(--af-border);
}
.af-code-diff-error strong,
.af-code-diff-error p {
  margin: 0;
}
.af-code-diff-error p {
  margin-top: 8px;
  color: var(--af-text-secondary);
  font-size: 14px;
}
</style>
