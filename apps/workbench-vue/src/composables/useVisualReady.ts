import { onBeforeUnmount, watch, type Ref } from 'vue'
import { useRoute } from 'vue-router'

const REQUIRED_FACES = [
  { family: 'AF Sans', sample: '订单导出', size: '18px' },
  { family: 'AF Latin', sample: 'AgentForge', size: '18px' },
] as const

/** True when FontFaceSet reports the face loaded and fonts.check passes. */
export async function assertVisualFonts(): Promise<boolean> {
  await document.fonts.ready
  for (const face of REQUIRED_FACES) {
    const probe = `${face.size} "${face.family}"`
    if (!document.fonts.check(probe, face.sample)) return false
  }
  const loaded = [...document.fonts].filter(face => face.status === 'loaded')
  for (const required of REQUIRED_FACES) {
    const hit = loaded.some(face => face.family.replace(/["']/g, '') === required.family)
    if (!hit) return false
  }
  return true
}

export type VisualReadyOptions = {
  /** When true, sets data-visual-error and never marks ready. */
  failed?: Ref<boolean | string>
}

/**
 * Publish data-visual-ready only after the page gate is true, fonts load, and one frame paints.
 * Clears on route change / unmount. Async work is generation-guarded so stale pages cannot win.
 */
export function useVisualReady(ready: Ref<boolean>, options: VisualReadyOptions = {}) {
  const route = useRoute()
  let generation = 0

  function clearReady() {
    delete document.documentElement.dataset.visualReady
  }

  function clearError() {
    delete document.documentElement.dataset.visualError
  }

  async function markReady() {
    const current = ++generation
    clearReady()
    clearError()

    const failure = options.failed?.value
    if (failure) {
      document.documentElement.dataset.visualError =
        typeof failure === 'string' && failure ? failure : 'visual-subsystem-failed'
      return
    }

    if (!ready.value) return

    const fontsOk = await assertVisualFonts()
    if (current !== generation) return
    if (!fontsOk) {
      document.documentElement.dataset.visualError = 'fonts-not-ready'
      return
    }

    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
    if (current !== generation) return
    if (!ready.value || options.failed?.value) return

    document.documentElement.dataset.visualReady = 'true'
    if (route.query.fixture) document.documentElement.dataset.visualTest = 'true'
    else delete document.documentElement.dataset.visualTest
  }

  const stopReady = watch(ready, () => { void markReady() }, { immediate: true })
  const stopFailed = options.failed
    ? watch(options.failed, () => { void markReady() })
    : undefined
  const stopRoute = watch(() => route.fullPath, () => {
    generation += 1
    clearReady()
    clearError()
    void markReady()
  })

  onBeforeUnmount(() => {
    generation += 1
    stopReady()
    stopFailed?.()
    stopRoute()
    clearReady()
    clearError()
  })
}
