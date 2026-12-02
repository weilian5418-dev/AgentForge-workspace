import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import {
  GOAL_MAX_LENGTH_LIVE,
  applyPromptTemplateWithinLimit,
  clampGoalToLimit,
  mergePromptTemplate,
} from '../src/features/tasks/promptTemplates'
import { useTaskHandoffStore } from '../src/stores/task-handoff'

describe('prompt template length guards', () => {
  it('refuses template appends that would exceed the live limit', () => {
    const current = 'x'.repeat(GOAL_MAX_LENGTH_LIVE - 4)
    const result = applyPromptTemplateWithinLimit(current, '追加模板内容', GOAL_MAX_LENGTH_LIVE)
    expect(result.ok).toBe(false)
    if (!result.ok) {
      expect(result.value).toBe(current)
      expect(result.reason).toMatch(/上限/)
    }
  })

  it('applies templates that still fit', () => {
    const result = applyPromptTemplateWithinLimit('完成导出', '并补齐测试', GOAL_MAX_LENGTH_LIVE)
    expect(result).toEqual({ ok: true, value: mergePromptTemplate('完成导出', '并补齐测试') })
  })

  it('clamps oversized handoff goals for live mode', () => {
    const oversized = 'y'.repeat(GOAL_MAX_LENGTH_LIVE + 40)
    const clamped = clampGoalToLimit(oversized, GOAL_MAX_LENGTH_LIVE)
    expect(clamped.truncated).toBe(true)
    expect(clamped.value.length).toBe(GOAL_MAX_LENGTH_LIVE)
  })
})

describe('overview → new-task file handoff', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('carries every selected File into the new-task input list once', () => {
    const handoff = useTaskHandoffStore()
    const files = [new File(['a'], 'a.md'), new File(['b'], 'b.md'), new File(['c'], 'c.pdf')]
    handoff.setFiles(files)
    expect(handoff.takeFiles()).toEqual(files)
    expect(handoff.takeFiles()).toEqual([])
  })
})
