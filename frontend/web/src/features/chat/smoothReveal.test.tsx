import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { revealSegments, useRevealed } from './smoothReveal'

describe('revealSegments', () => {
  it('ends on whole words, never stepping back past text already shown', () => {
    const segs = [{ text: 'First line\nsecond line' }]
    const shown = (n: number) => revealSegments(segs, n)[0].text
    expect(shown(13)).toBe('First line\n') // "se" of "second" waits for the whole word
    expect(shown(18)).toBe('First line\nsecond ')
    let prev = 0
    for (let n = 0; n <= segs[0].text.length; n++) {
      const len = shown(n).length
      expect(len).toBeGreaterThanOrEqual(prev) // monotonic: nothing disappears as more is revealed
      prev = len
    }
    expect(shown(4)).toBe('') // inside the first word
  })

  it('marks a segment complete only when all of it is shown', () => {
    const out = revealSegments([{ text: 'Done. ' }, { text: 'Next part' }], 8)
    expect(out.map((s) => [s.text, s.complete])).toEqual([
      ['Done. ', true],
      ['', false],
    ])
  })
})

describe('useRevealed', () => {
  let frames: FrameRequestCallback[]
  let t = 0
  const step = (ms: number, times = 1) => {
    for (let i = 0; i < times; i++) {
      t += ms
      const run = frames
      frames = []
      act(() => run.forEach((f) => f(t)))
    }
  }
  beforeEach(() => {
    frames = []
    t = 0
    vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f))
    vi.stubGlobal('cancelAnimationFrame', () => undefined)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('streams new text from where shorter text left off after a reset, not in one burst', () => {
    const { result, rerender } = renderHook(({ total }) => useRevealed('m-reset', total, true, true), { initialProps: { total: 200 } })
    step(16, 120) // ~2 s: well into the first attempt
    const before = result.current
    expect(before).toBeGreaterThan(100)
    rerender({ total: 0 }) // the server re-asked the model: the text is cleared
    step(16)
    expect(result.current).toBe(0)
    rerender({ total: 200 }) // the new attempt arrives whole
    step(16)
    expect(result.current).toBeLessThan(10) // a frame's worth, not everything up to the old position
  })
})
