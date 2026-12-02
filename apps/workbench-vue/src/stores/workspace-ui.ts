import { defineStore } from 'pinia'
import { ref } from 'vue'

/** Shared chrome state for header dialogs opened from pages. */
export const useWorkspaceUiStore = defineStore('workspace-ui', () => {
  const projectPickerOpen = ref(false)

  function openProjectPicker() {
    projectPickerOpen.value = true
  }

  return { projectPickerOpen, openProjectPicker }
})
