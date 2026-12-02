/** Shared goal prompt templates for Overview and New Task pages. */

export const PROMPT_TEMPLATES = [
  '实现一个新功能，并补齐接口与回归测试',
  '定位并修复问题，说明复现步骤与验收标准',
  '审查现有实现，列出风险并给出修改建议',
  '补充测试并提升边界场景覆盖',
] as const

export type PromptTemplate = (typeof PROMPT_TEMPLATES)[number]

export const GOAL_MAX_LENGTH_REFERENCE = 4096
export const GOAL_MAX_LENGTH_LIVE = 512

/** Append template when the field already has content; otherwise fill it. */
export function mergePromptTemplate(current: string, template: string): string {
  const trimmed = current.trim()
  return trimmed ? `${trimmed}；${template}` : template
}

export type PromptTemplateApplyResult =
  | { ok: true; value: string }
  | { ok: false; reason: string; value: string }

/**
 * Apply a prompt template without silently truncating user text.
 * If the merged result would exceed maxLength, keep the original content.
 */
export function applyPromptTemplateWithinLimit(
  current: string,
  template: string,
  maxLength: number,
): PromptTemplateApplyResult {
  const next = mergePromptTemplate(current, template)
  if (next.length <= maxLength) return { ok: true, value: next }
  return {
    ok: false,
    value: current,
    reason: `追加后将超过 ${maxLength} 字上限，请先缩短任务目标后再使用模板`,
  }
}

/** Cap an incoming draft to the active mode limit; reports whether truncation happened. */
export function clampGoalToLimit(goal: string, maxLength: number): { value: string; truncated: boolean } {
  if (goal.length <= maxLength) return { value: goal, truncated: false }
  return { value: goal.slice(0, maxLength), truncated: true }
}
