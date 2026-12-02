import { describe, expect, it } from 'vitest'

/** Mirror of assertVisualFonts without importing Vue modules (node vitest has no DOM). */
function assertVisualFontsLike(fonts: {
  check: (probe: string, sample?: string) => boolean
  faces: Array<{ family: string; status: string }>
}): boolean {
  const required = [
    { family: 'AF Sans', sample: '订单导出', size: '18px' },
    { family: 'AF Latin', sample: 'AgentForge', size: '18px' },
  ]
  for (const face of required) {
    if (!fonts.check(`${face.size} "${face.family}"`, face.sample)) return false
  }
  const loaded = fonts.faces.filter(face => face.status === 'loaded')
  for (const requiredFace of required) {
    const hit = loaded.some(face => face.family.replace(/["']/g, '') === requiredFace.family)
    if (!hit) return false
  }
  return true
}

describe('assertVisualFonts contract', () => {
  it('requires fonts.check and a loaded FontFace record', () => {
    expect(assertVisualFontsLike({
      check: (probe) => probe.includes('AF Sans') || probe.includes('AF Latin'),
      faces: [
        { family: 'AF Sans', status: 'loaded' },
        { family: 'AF Latin', status: 'loaded' },
      ],
    })).toBe(true)
  })

  it('fails when FontFaceSet has no matching loaded face', () => {
    expect(assertVisualFontsLike({
      check: () => true,
      faces: [{ family: 'Other', status: 'loaded' }],
    })).toBe(false)
  })
})
