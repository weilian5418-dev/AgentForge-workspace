import { describe, expect, it, vi } from 'vitest'
import {
  buildRunCreateBody,
  runCreateModeForAssignment,
  uploadAllInputs,
} from '../src/features/tasks/createRunRequest'
import {
  GOAL_MAX_LENGTH_LIVE,
  applyPromptTemplateWithinLimit,
} from '../src/features/tasks/promptTemplates'

describe('run create request mapping', () => {
  it('maps scheduling modes into the create-run contract', () => {
    expect(runCreateModeForAssignment('auto')).toBe('auto')
    expect(runCreateModeForAssignment('manual')).toBe('team')
    expect(buildRunCreateBody({
      projectId: 'proj-1',
      goal: '  导出订单  ',
      assignmentMode: 'auto',
      inputRefs: ['input-a'],
      outputs: ['code'],
      maxTokens: 1000,
      maxWallTimeSeconds: 60,
    }).mode).toBe('auto')
    expect(buildRunCreateBody({
      projectId: 'proj-1',
      goal: '手动拆分角色',
      assignmentMode: 'manual',
      inputRefs: [],
      outputs: ['markdown'],
      maxTokens: 2000,
      maxWallTimeSeconds: 120,
    })).toMatchObject({
      mode: 'team',
      goal: '手动拆分角色',
      outputs: ['markdown'],
    })
  })

  it('uploads every attachment before create', async () => {
    const files = [new File(['a'], 'a.md'), new File(['b'], 'b.md'), new File(['c'], 'c.md')]
    const upload = vi.fn(async (file: File) => `ref:${file.name}`)
    await expect(uploadAllInputs(files, upload)).resolves.toEqual(['ref:a.md', 'ref:b.md', 'ref:c.md'])
    expect(upload).toHaveBeenCalledTimes(3)
  })

  it('does not invent remaining refs when an upload fails', async () => {
    const files = [new File(['a'], 'a.md'), new File(['b'], 'b.md')]
    const upload = vi.fn(async (file: File) => {
      if (file.name === 'b.md') throw new Error('upload failed')
      return `ref:${file.name}`
    })
    await expect(uploadAllInputs(files, upload)).rejects.toThrow('upload failed')
    expect(upload).toHaveBeenCalledTimes(2)
  })

  it('does not silently truncate prompt template appends past the max length', () => {
    const current = 'x'.repeat(GOAL_MAX_LENGTH_LIVE - 4)
    const result = applyPromptTemplateWithinLimit(current, '追加模板内容', GOAL_MAX_LENGTH_LIVE)
    expect(result.ok).toBe(false)
    expect(result.value).toBe(current)
  })
})
