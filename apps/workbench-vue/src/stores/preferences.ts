import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { shouldUseReferenceFromUrl } from '@/app/runtime'

export const usePreferencesStore = defineStore('preferences', () => {
  const referenceLocked = shouldUseReferenceFromUrl(typeof window === 'undefined' ? '' : window.location.search)
  let saved: Record<string, unknown> = {}
  if (!referenceLocked) {
    try { saved = JSON.parse(localStorage.getItem('af-preferences') || '{}') } catch { /* use defaults */ }
  }
  const reducedMotion = ref(referenceLocked ? true : saved.reducedMotion === true)
  const theme = ref<'light' | 'dark' | 'system'>(
    referenceLocked ? 'light' : (saved.theme === 'dark' || saved.theme === 'system' ? saved.theme : 'light'),
  )
  const accent = ref<'lavender' | 'gray' | 'amber'>(
    referenceLocked ? 'lavender' : (saved.accent === 'gray' || saved.accent === 'amber' ? saved.accent : 'lavender'),
  )
  const conversationWidth = ref(602)
  const managementCollapsed = ref(false)

  function applyAppearance() {
    // Reference capture must ignore saved user chrome so screenshots stay deterministic.
    if (referenceLocked || shouldUseReferenceFromUrl(window.location.search)) {
      document.documentElement.dataset.theme = 'light'
      document.documentElement.dataset.accent = 'lavender'
      document.documentElement.dataset.reducedMotion = 'true'
      return
    }
    document.documentElement.dataset.theme = theme.value === 'system'
      ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light') : theme.value
    document.documentElement.dataset.accent = accent.value
    document.documentElement.dataset.reducedMotion = String(reducedMotion.value)
  }
  watch([theme, accent, reducedMotion], applyAppearance, { immediate: true })
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyAppearance)
  function save() {
    if (referenceLocked || shouldUseReferenceFromUrl(window.location.search)) return false
    try {
      localStorage.setItem('af-preferences', JSON.stringify({ theme: theme.value, accent: accent.value, reducedMotion: reducedMotion.value }))
      return true
    } catch { return false }
  }

  function setReducedMotion(value: boolean) {
    reducedMotion.value = value
  }

  return {
    reducedMotion,
    theme,
    accent,
    conversationWidth,
    managementCollapsed,
    setReducedMotion,
    save,
  }
})
