export type AssignmentMode = 'auto' | 'manual'

export type RunCreateMode = 'auto' | 'single' | 'team'

/** Map UI scheduling choice onto the backend RunCreateRequest.mode contract. */
export function runCreateModeForAssignment(assignmentMode: AssignmentMode): RunCreateMode {
  return assignmentMode === 'auto' ? 'auto' : 'team'
}

export type BuildRunCreateBodyInput = {
  projectId: string
  goal: string
  assignmentMode: AssignmentMode
  inputRefs: string[]
  outputs: Array<'code' | 'markdown' | 'pptx'>
  maxTokens: number
  maxWallTimeSeconds: number
}

export function buildRunCreateBody(input: BuildRunCreateBodyInput) {
  return {
    projectId: input.projectId,
    goal: input.goal.trim(),
    mode: runCreateModeForAssignment(input.assignmentMode),
    inputRefs: input.inputRefs,
    outputs: input.outputs,
    executionProfile: 'container' as const,
    failurePolicy: 'dependency-aware' as const,
    budget: {
      maxTokens: input.maxTokens,
      maxWallTimeSeconds: input.maxWallTimeSeconds,
    },
  }
}

/**
 * Upload every file before create. Stops on the first failure and does not
 * invent refs for remaining files — callers must not create the run afterward.
 */
export async function uploadAllInputs(
  files: readonly File[],
  upload: (file: File) => Promise<string>,
  cache: Map<File, string> = new Map(),
): Promise<string[]> {
  const refs: string[] = []
  for (const file of files) {
    let ref = cache.get(file)
    if (!ref) {
      ref = await upload(file)
      cache.set(file, ref)
    }
    refs.push(ref)
  }
  return refs
}
