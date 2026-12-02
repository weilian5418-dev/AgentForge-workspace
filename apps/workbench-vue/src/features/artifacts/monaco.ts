import * as monaco from 'monaco-editor/editor/editor.api.js'
import 'monaco-editor/languages/definitions/typescript/register.js'
import 'monaco-editor/languages/definitions/javascript/register.js'
import 'monaco-editor/languages/definitions/python/register.js'
import 'monaco-editor/languages/definitions/html/register.js'
import EditorWorker from 'monaco-editor/editor/editor.worker.js?worker'

self.MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
}

async function waitForBox(container: HTMLElement, attempts = 45): Promise<void> {
  for (let i = 0; i < attempts; i++) {
    if (container.clientWidth > 8 && container.clientHeight > 8) return
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  }
  // Narrow/hidden work-surface tabs can still reach mount; layout() no-ops safely at 0×0.
}

function waitForDiffUpdate(editor: monaco.editor.IStandaloneDiffEditor): Promise<void> {
  return new Promise(resolve => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      subscription.dispose()
      resolve()
    }
    const subscription = editor.onDidUpdateDiff(() => {
      requestAnimationFrame(() => finish())
    })
    // Empty or identical models may not fire; fall back after a frame pair.
    requestAnimationFrame(() => requestAnimationFrame(() => finish()))
  })
}

export type MountDiffHandle = {
  dispose: () => void
  whenReady: Promise<void>
}

export function mountDiff(
  container: HTMLElement,
  original: string,
  modified: string,
  language = 'typescript',
): MountDiffHandle {
  monaco.editor.defineTheme('agentforge-diff', {
    base: 'vs-dark',
    inherit: true,
    rules: [],
    colors: {
      'editor.background': '#2D3137',
      'editor.lineHighlightBackground': '#34383F',
      'diffEditor.insertedTextBackground': '#23863630',
    },
  })

  const editor = monaco.editor.createDiffEditor(container, {
    readOnly: true,
    originalEditable: false,
    renderSideBySide: false,
    automaticLayout: true,
    minimap: { enabled: false },
    fontFamily: 'AF Mono',
    fontSize: 17,
    lineHeight: 27,
    scrollBeyondLastLine: false,
    theme: 'agentforge-diff',
    renderOverviewRuler: false,
    wordWrap: 'on',
    diffWordWrap: 'on',
    folding: false,
    links: false,
  })

  const originalModel = monaco.editor.createModel(original, language)
  const modifiedModel = monaco.editor.createModel(modified, language)
  editor.setModel({ original: originalModel, modified: modifiedModel })

  const whenReady = (async () => {
    await waitForBox(container)
    await document.fonts.ready
    document.fonts.check('17px "AF Mono"', 'const')
    editor.layout()
    await waitForDiffUpdate(editor)
    editor.layout()
  })()

  return {
    whenReady,
    dispose: () => {
      editor.dispose()
      originalModel.dispose()
      modifiedModel.dispose()
    },
  }
}
