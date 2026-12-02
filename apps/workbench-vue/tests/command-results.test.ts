import { describe, expect, it } from 'vitest'
import { clampActiveResult } from '../src/features/command/commandResults'

describe('command palette result index', () => {
  it('clamps the active index when the result list shrinks', () => {
    expect(clampActiveResult(5, 3)).toBe(2)
    expect(clampActiveResult(0, 0)).toBe(0)
    expect(clampActiveResult(-1, 4)).toBe(0)
    expect(clampActiveResult(1, 4)).toBe(1)
  })
})
