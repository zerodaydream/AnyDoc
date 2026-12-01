import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { act, createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AudioLocation } from '../../lib/api'
import type { ViewerHandle, ViewerState } from '../core/contract'
import { adapters, usesRenditions } from '../core/registry'
import { bucket, clock, index, searchWords, wordAt, type TranscriptDoc } from './audio'
import AudioViewer from './AudioViewer'

// Shape written by backend/extraction/formats/audio/extractor.py (transcript.json).
const doc: TranscriptDoc = {
  duration: 65_000,
  speakers: 2,
  language: 'en',
  low: 0.7,
  peaks_per_s: 10,
  peaks: Array.from({ length: 650 }, (_, i) => i % 100),
  paragraphs: [
    { speaker: 0, words: [['Welcome', 500, 900, 0.99], ['to', 950, 1050, 0.98], ['the', 1100, 1200, 0.97], ['review.', 1250, 1800, 0.95]] },
    { speaker: 1, words: [['The', 61_000, 61_200, 0.96], ['deposit', 61_300, 61_800, 0.4], ['is', 61_900, 62_000, 0.99], ['paid.', 62_100, 62_600, 0.9]] },
  ],
}
const loc = (start: number, end: number, startMs: number, endMs: number): AudioLocation => ({
  kind: 'audio',
  regions: [{ start_ms: startMs, end_ms: endMs, word_start: start, word_end: end }],
  speaker: 'Speaker 2',
})

let play: ReturnType<typeof vi.fn>
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(doc), { status: 200 })))
  play = vi.fn(async () => undefined)
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play as never) // jsdom has no media playback
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

async function open() {
  const ref = createRef<ViewerHandle>()
  const states: ViewerState[] = []
  const view = render(<AudioViewer src="/f" renditions="/r" format="audio" ref={ref} onState={(s) => states.push(s)} />)
  await waitFor(() => expect(states[states.length - 1]?.status).toBe('ready'))
  const audio = view.container.querySelector('audio')!
  return { ref, audio, last: () => states[states.length - 1] }
}

describe('helpers', () => {
  it('finds the word playing at a time', () => {
    const { words } = index(doc)
    expect(wordAt(words, 0)).toBe(-1)
    expect(wordAt(words, 1000)).toBe(1) // inside "to"
    expect(wordAt(words, 30_000)).toBe(3) // between paragraphs: the last word spoken
    expect(wordAt(words, 61_350)).toBe(5)
  })

  it('formats times like the backend labels', () => {
    expect(clock(0)).toBe('0:00')
    expect(clock(65_400)).toBe('1:05')
    expect(clock(3_725_000)).toBe('1:02:05')
  })

  it('finds phrases across paragraphs, ignoring case and punctuation', () => {
    const { words } = index(doc)
    expect(searchWords(words, 'REVIEW the')).toEqual([[3, 5]])
    expect(searchWords(words, 'depo')).toEqual([[5, 6]]) // the last word may be a prefix
    expect(searchWords(words, ' ')).toEqual([])
  })

  it('folds peaks into bars by maximum', () => {
    expect(bucket([1, 5, 2, 9, 3, 4], 3)).toEqual([5, 9, 4])
    expect(bucket([], 10)).toEqual([])
  })

  it('is registered for the audio format and waits for its renditions', () => {
    expect(adapters.audio).toBeDefined()
    expect(usesRenditions.has('audio')).toBe(true)
  })
})

describe('AudioViewer', () => {
  it('shows speakers, start times and marks low-confidence words', async () => {
    await open()
    expect(screen.getByText('Speaker 1')).toBeInTheDocument()
    expect(screen.getByText('Speaker 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '1:01' })).toBeInTheDocument()
    const low = screen.getByText('deposit')
    expect(low).toHaveClass('ad-aud-low')
    expect(low.title).toMatch(/Low confidence \(40%\)/)
    expect(screen.getByText('1:05', { exact: false })).toBeInTheDocument() // duration in the player
    expect(screen.getByRole('slider', { name: 'Seek' })).toHaveAttribute('aria-valuemax', '65')
  })

  it('highlights a citation, seeks to it without playing, and plays just the cited part', async () => {
    const { ref, audio } = await open()
    act(() => {
      ref.current!.highlight([{ location: loc(4, 6, 61_000, 61_800), label: '2' }])
      ref.current!.navigateTo(loc(4, 6, 61_000, 61_800))
    })
    expect(screen.getByText('The')).toHaveClass('ad-aud-hit')
    expect(screen.getByText('deposit')).toHaveClass('ad-aud-hit')
    expect(screen.getByText('is')).not.toHaveClass('ad-aud-hit')
    expect(audio.currentTime).toBe(61) // ready to play from the evidence
    expect(play).not.toHaveBeenCalled()
    expect(document.querySelector('.ad-aud-band')).toBeInTheDocument() // marked on the waveform too
    fireEvent.click(screen.getByRole('button', { name: /Play cited part, 1:01 to 1:01/ }))
    expect(play).toHaveBeenCalledTimes(1)
    act(() => ref.current!.clearHighlights())
    expect(screen.getByText('The')).not.toHaveClass('ad-aud-hit')
  })

  it('seeks and plays from a clicked word or paragraph time', async () => {
    const { audio } = await open()
    fireEvent.click(screen.getByText('review.'))
    expect(audio.currentTime).toBe(1.25)
    expect(play).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '1:01' }))
    expect(audio.currentTime).toBe(61)
  })

  it('glides the transcript along with playback, and jumps when motion is turned down', async () => {
    const scrollBy = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollBy', { value: scrollBy, configurable: true })
    vi.spyOn(HTMLMediaElement.prototype, 'paused', 'get').mockReturnValue(false)
    const reduce = (on: boolean) =>
      vi.stubGlobal('matchMedia', (q: string) => ({ matches: on && q.includes('reduce') }) as MediaQueryList)
    reduce(false)
    const { audio } = await open()
    audio.currentTime = 61.3
    act(() => void audio.dispatchEvent(new Event('play')))
    await waitFor(() => expect(screen.getByText('deposit')).toHaveAttribute('data-now'))
    expect(scrollBy).toHaveBeenCalledWith(expect.objectContaining({ behavior: 'smooth' }))
    reduce(true)
    scrollBy.mockClear()
    audio.currentTime = 1.0
    act(() => void audio.dispatchEvent(new Event('seeked')))
    await waitFor(() => expect(screen.getByText('to')).toHaveAttribute('data-now'))
    expect(scrollBy).not.toHaveBeenCalled()
    delete (HTMLElement.prototype as Partial<HTMLElement>).scrollBy
  })

  it('finds words and steps through matches', async () => {
    const { ref } = await open()
    act(() => ref.current!.search('the'))
    expect(screen.getByText('the')).toHaveClass('ad-aud-found')
    act(() => ref.current!.search('the'))
    expect(screen.getByText('The')).toHaveClass('ad-aud-found')
    expect(screen.getByText('the')).not.toHaveClass('ad-aud-found')
  })

  it('zooms the transcript text and reports the scale', async () => {
    const { ref, last } = await open()
    act(() => ref.current!.zoom('in'))
    expect(last().scale).toBe(1.1)
    act(() => ref.current!.zoom('fit-width'))
    expect(last().scale).toBe(1)
  })

  it('cycles playback speed', async () => {
    const { audio } = await open()
    fireEvent.click(screen.getByRole('button', { name: 'Playback speed 1×' }))
    expect(audio.playbackRate).toBe(1.25)
  })

  it('reports an error when the transcript cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 404 })))
    const states: ViewerState[] = []
    render(<AudioViewer src="/f" renditions="/r" format="audio" ref={createRef()} onState={(s) => states.push(s)} />)
    await waitFor(() => expect(states[states.length - 1]).toEqual({ status: 'error', message: 'The transcript could not be loaded.' }))
  })
})
