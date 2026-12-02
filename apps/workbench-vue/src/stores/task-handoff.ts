import { defineStore } from 'pinia'
import { ref } from 'vue'

/**
 * Short-lived File handoff from Overview → New Task.
 * File objects cannot travel in the URL; consume once after navigation.
 */
export const useTaskHandoffStore = defineStore('task-handoff', () => {
  const pendingFiles = ref<File[]>([])

  function setFiles(files: readonly File[]) {
    pendingFiles.value = [...files]
  }

  function takeFiles(): File[] {
    const files = pendingFiles.value
    pendingFiles.value = []
    return files
  }

  function clear() {
    pendingFiles.value = []
  }

  return { pendingFiles, setFiles, takeFiles, clear }
})
