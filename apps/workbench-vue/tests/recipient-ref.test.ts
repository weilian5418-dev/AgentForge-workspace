import { describe, expect, it } from 'vitest'
import { resolveRecipientRef, syncRecipientSelection } from '../src/features/conversation/recipientRef'

describe('message recipient refs', () => {
  const recipients = [
    { id: 'exec-1', label: 'Frontend · Codex CLI' },
    { id: 'exec-2', label: 'Backend · Claude Code' },
  ]

  it('never treats display labels such as 自动调度 as recipientRef', () => {
    expect(resolveRecipientRef('自动调度', recipients)).toBeUndefined()
    expect(resolveRecipientRef('自动调度', undefined)).toBeUndefined()
    expect(resolveRecipientRef('exec-1', recipients)).toBe('exec-1')
  })

  it('clears stale selections after async recipient updates', () => {
    expect(syncRecipientSelection('exec-1', [])).toBe('')
    expect(syncRecipientSelection('exec-gone', recipients)).toBe('')
    expect(syncRecipientSelection('exec-2', recipients)).toBe('exec-2')
    expect(syncRecipientSelection('exec-1', undefined)).toBe('')
  })
})
