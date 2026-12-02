<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'
import { VueFlow, MarkerType, useVueFlow } from '@vue-flow/core'
import { useResizeObserver } from '@vueuse/core'
import { Minus, Plus, Maximize2 } from 'lucide-vue-next'
import { Background } from '@vue-flow/background'
import type { AgentRoleViewModel, DependencyViewModel } from '@/domain/view-models'
import AgentNode from './AgentNode.vue'
import { buildGraph } from './graph-layout'
import { shouldUseReferenceFromUrl } from '@/app/runtime'
import '@vue-flow/core/dist/style.css'

const props = defineProps<{
  roles: readonly AgentRoleViewModel[]
  dependencies: readonly DependencyViewModel[]
  compact?: boolean
}>()

const emit = defineEmits<{ ready: []; error: [message: string] }>()

const graph = computed(() => buildGraph(props.roles, props.dependencies))
const flowId = useId()
const host = ref<HTMLElement | null>(null)
const isReference = shouldUseReferenceFromUrl(window.location.search)
const { fitView, zoomIn, zoomOut, viewport, onPaneReady, getNodes } = useVueFlow({ id: flowId })
const zoomLabel = computed(() => `${Math.round(viewport.value.zoom * 100)}%`)
let fittedOnce = false
let paneReady = false

async function waitForNodeBoxes(attempts = 40): Promise<boolean> {
  for (let i = 0; i < attempts; i++) {
    const nodes = getNodes.value
    if (nodes.length && nodes.every(node => (node.dimensions?.width ?? 0) > 0 && (node.dimensions?.height ?? 0) > 0)) {
      return true
    }
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  }
  return false
}

async function fit(options: { force?: boolean; announce?: boolean } = {}) {
  if (props.compact) return
  if (!paneReady) return
  if (isReference && fittedOnce && !options.force) return
  await nextTick()
  const hostBox = host.value
  const hostVisible = Boolean(hostBox && hostBox.clientWidth > 8 && hostBox.clientHeight > 8)
  if (!hostVisible) {
    // Narrow work-surface tabs hide the canvas; do not fail visual-ready.
    if (options.announce !== false) emit('ready')
    return
  }
  const sized = await waitForNodeBoxes()
  if (!sized && isReference) {
    emit('error', '执行图画布节点尺寸未就绪')
    return
  }
  // Reference targets ~100% zoom; keep a thin padding so nodes are not clipped.
  await fitView({
    padding: isReference ? 0.04 : 0.12,
    minZoom: isReference ? 0.85 : 0.15,
    maxZoom: 1,
    duration: 0,
  })
  fittedOnce = true
  if (options.announce !== false) emit('ready')
}

onPaneReady(() => {
  paneReady = true
  void fit({ force: true })
})

useResizeObserver(host, () => {
  if (isReference) {
    // Only recover from a deferred hidden mount; do not refit every resize.
    if (!fittedOnce && paneReady) void fit({ force: true })
    return
  }
  void fit({ force: true, announce: false })
})

watch(() => props.roles, () => {
  fittedOnce = false
  void fit({ force: true })
}, { deep: true })

onMounted(() => {
  if (props.compact) {
    emit('ready')
    return
  }
  // Narrow work-surface hides the canvas with display:none; VueFlow may never
  // fire onPaneReady until shown. Do not block page visual-ready on that.
  void nextTick(() => {
    const el = host.value
    if (!el) return
    if (el.clientWidth <= 8 || el.clientHeight <= 8) emit('ready')
  })
})
</script>

<template>
  <section ref="host" class="af-flow" :data-compact="compact" aria-label="Agent 执行路径" data-region="graph">
    <div class="af-flow-toolbar">
      <strong>{{ compact ? '协作路径' : '执行路径' }}</strong>
      <div v-if="!compact">
        <button type="button" aria-label="缩小画布" @click="zoomOut()"><Minus :size="16" /></button>
        <span>{{ zoomLabel }}</span>
        <button type="button" aria-label="放大画布" @click="zoomIn()"><Plus :size="16" /></button>
        <button type="button" aria-label="适应画布" @click="fit({ force: true, announce: false })"><Maximize2 :size="16" /></button>
      </div>
    </div>
    <div v-if="compact" class="af-compact-graph">
      <svg class="af-compact-edges" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <path d="M 26 50 H 32 V 25 H 38 M 32 50 V 75 H 38 M 63 25 H 68 V 50 H 75 M 63 75 H 68 V 50" />
      </svg>
      <div v-for="role in roles" :key="role.id" :class="['af-compact-role', role.label.toLowerCase()]">
        <strong>{{ role.label }}</strong>
        <span>{{ role.harness }}</span>
      </div>
    </div>
    <VueFlow
      v-else
      :id="flowId"
      :nodes="graph.nodes"
      :edges="graph.edges"
      :nodes-draggable="false"
      :nodes-connectable="false"
      :default-edge-options="{ type: 'smoothstep', markerEnd: MarkerType.ArrowClosed }"
      :min-zoom="0.15"
      :max-zoom="1.5"
    >
      <template #node-agent="nodeProps">
        <AgentNode v-bind="nodeProps" />
      </template>
      <Background :gap="24" :size="1" pattern-color="#e8e2f1" />
    </VueFlow>
    <ul class="af-flow-a11y">
      <li v-for="role in roles" :key="role.id">
        {{ role.label }} · {{ role.harness }} · {{ role.status }}
      </li>
    </ul>
  </section>
</template>

<style scoped>
.af-flow {
  height: 355px;
  overflow: hidden;
  border: 1px solid var(--af-border);
  border-radius: 10px;
  position: relative;
  background: #fbfafe;
  display: grid;
  grid-template-rows: 48px minmax(0,1fr);
}
.af-flow-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 0 14px; font-size: 17px; }
.af-flow-toolbar > div { display: flex; align-items: center; gap: 2px; }
.af-flow-toolbar button { display: grid; place-items: center; width: 32px; height: 32px; border: 1px solid var(--af-border); background: var(--af-surface); border-radius: 6px; color: var(--af-text-secondary); }
.af-flow-toolbar span { min-width: 48px; text-align: center; font-size: 14px; }
.af-flow[data-compact='true'] { height: 252px; }
.af-flow-a11y {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
}
.af-compact-graph { display:grid; grid-template-columns:1fr 1fr; gap:12px; padding:16px; position:relative; }
.af-compact-edges { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; stroke:var(--af-accent); fill:none; stroke-width:1.5; }
.af-compact-role { border:1px solid var(--af-border); border-radius:8px; padding:10px 12px; background:var(--af-surface); display:grid; gap:4px; z-index:1; }
.af-compact-role strong { font-size:15px; }
.af-compact-role span { font-size:13px; color:var(--af-text-secondary); }
</style>
