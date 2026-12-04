import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { act, createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AudioLocation, Corrections, CorrectionsChange } from '../../lib/api'
import type { ViewerHandle, ViewerState } from '../core/contract'
import { adapters, usesRenditions } from '../core/registry'
import { bucket, clock, index, overlay, replaceAll, searchWords, unitOf, wordAt, type TranscriptDoc } from './audio'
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

// A stand-in for the corrections API: keeps a revision, edits and names; `stale` makes the next save conflict.
let saved: Corrections
let posts: CorrectionsChange[]
let stale: boolean
let hold: Promise<void> | null // while set, saves wait for it (a slow server)
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
async function server(url: string, init?: RequestInit): Promise<Response> {
  if (!url.endsWith('/corrections')) return reply(doc)
  if (init?.method !== 'POST') return reply(saved)
  const c = JSON.parse(String(init.body)) as CorrectionsChange
  posts.push(c)
  if (hold) await hold
  if (stale) {
    stale = false
    saved = { ...saved, revision: saved.revision + 1 }
    return reply({ error: { code: 'stale', message: 'stale' } }, 409)
  }
  const kept = c.revert_all ? [] : saved.edits.filter((e) => !c.revert?.includes(e.start) && !c.edits?.some((n) => n.start <= e.start && e.end <= n.end))
  const speakers = c.revert_all ? {} : { ...saved.speakers }
  for (const [k, v] of Object.entries(c.speakers ?? {})) if (v) speakers[k] = v
  saved = { revision: saved.revision + 1, edits: [...kept, ...(c.edits ?? [])].sort((a, b) => a.start - b.start), speakers, updated_at: 'now' }
  return reply(saved)
}

let play: ReturnType<typeof vi.fn>
beforeEach(() => {
  saved = { revision: 0, edits: [], speakers: {}, updated_at: null }
  posts = []
  stale = false
  hold = null
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', vi.fn(server))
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
  const view = render(<AudioViewer src="/api/documents/d1/file" renditions="/r" format="audio" ref={ref} onState={(s) => states.push(s)} />)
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

  it('lays corrections over the recogniser words, keeping their indices and times', () => {
    const ix = index(doc)
    const v = overlay(ix, [
      { start: 1, end: 3, text: 'into our' }, // two words -> two words, one unit
      { start: 5, end: 6, text: 'retainer' },
      { start: 7, end: 8, text: '' }, // removed
    ])
    expect(v.words.map((w) => w[0])).toEqual(['Welcome', 'into our', 'review.', 'The', 'retainer', 'is'])
    expect(v.words[1]).toEqual(['into our', 950, 1200, 1]) // the time of the words it replaces, sure
    expect(v.spans[1]).toEqual([1, 3])
    expect(v.was[1]).toBe('to the')
    expect(v.paragraphs.map((p) => p.first)).toEqual([0, 3])
    expect(unitOf(v, 2)).toBe(1) // a word inside a correction shows on it
    expect(unitOf(v, 7)).toBe(5) // a removed word: the unit before
  })

  it('replaces whole words, keeping punctuation, never across a paragraph', () => {
    const v = overlay(index(doc), [])
    expect(replaceAll(v, 'review', 'meeting')).toEqual([{ start: 3, end: 4, text: 'meeting.' }])
    expect(replaceAll(v, 'revi', 'x')).toEqual([]) // finding allows a prefix; replacing does not
    expect(replaceAll(v, 'review the', 'x')).toEqual([]) // the phrase spans two paragraphs
    expect(replaceAll(v, 'THE deposit', 'The retainer')).toEqual([{ start: 4, end: 6, text: 'The retainer' }])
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

  it('offers Listen and Correct modes', async () => {
    const { last } = await open()
    expect(last().modes?.map((m) => m.label)).toEqual(['Listen', 'Correct'])
    expect(last().mode).toBe('listen')
  })

  async function correcting() {
    const o = await open()
    act(() => o.ref.current!.setMode!('correct'))
    expect(o.last().mode).toBe('correct')
    return o
  }

  it('corrects a clicked word, marks it, and restores it', async () => {
    await correcting()
    fireEvent.mouseUp(screen.getByText('deposit'))
    const field = screen.getByRole('textbox', { name: 'Correct “deposit”' })
    fireEvent.change(field, { target: { value: 'retainer' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    await waitFor(() => expect(screen.getByText('retainer')).toHaveClass('ad-aud-edited'))
    expect(posts[0]).toEqual({ revision: 0, edits: [{ start: 5, end: 6, text: 'retainer' }] })
    expect(screen.getByText('retainer')).toHaveAttribute('data-was', 'deposit') // the hover callout's text
    expect(screen.getByText('1 correction')).toBeInTheDocument()
    fireEvent.mouseUp(screen.getByText('retainer'))
    fireEvent.click(screen.getByRole('button', { name: /Restore/ }))
    await waitFor(() => expect(screen.getByText('deposit')).not.toHaveClass('ad-aud-edited'))
    expect(posts[1]).toEqual({ revision: 1, revert: [5] })
  })

  it('shows a correction before the save returns, and queues the next one on its revision', async () => {
    await correcting()
    let release = () => {}
    hold = new Promise((r) => (release = r))
    fireEvent.mouseUp(screen.getByText('deposit'))
    const field = screen.getByRole('textbox', { name: 'Correct “deposit”' })
    fireEvent.change(field, { target: { value: 'retainer' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    expect(screen.getByText('retainer')).toHaveClass('ad-aud-edited') // on screen while the save is held
    fireEvent.mouseUp(screen.getByText('is'))
    const next = screen.getByRole('textbox', { name: 'Correct “is”' })
    fireEvent.change(next, { target: { value: 'was' } })
    fireEvent.keyDown(next, { key: 'Enter' })
    expect(screen.getByText('was')).toHaveClass('ad-aud-edited')
    await waitFor(() => expect(posts).toHaveLength(1))
    await new Promise((r) => setTimeout(r, 50))
    expect(posts).toHaveLength(1) // the second save waits for the first
    act(() => release())
    await waitFor(() => expect(posts).toHaveLength(2))
    expect(posts[1].revision).toBe(1)
    await waitFor(() => expect(screen.getByText('2 corrections')).toBeInTheDocument())
  })

  it('corrects several selected words as one, within their paragraph', async () => {
    await correcting()
    const r = document.createRange()
    r.setStart(screen.getByText('The').firstChild!, 1)
    r.setEnd(screen.getByText('deposit').firstChild!, 3)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(r)
    fireEvent.mouseUp(screen.getByText('deposit'))
    const field = screen.getByRole('textbox', { name: 'Correct “The deposit”' })
    fireEvent.change(field, { target: { value: 'Their retainer' } })
    fireEvent.blur(field) // leaving the field saves
    await waitFor(() => expect(screen.getByText('Their retainer')).toBeInTheDocument())
    expect(posts[0].edits).toEqual([{ start: 4, end: 6, text: 'Their retainer' }])
  })

  it('escape cancels, and an unchanged word saves nothing', async () => {
    await correcting()
    fireEvent.mouseUp(screen.getByText('is'))
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Correct “is”' }), { key: 'Escape' })
    expect(screen.queryByRole('textbox', { name: 'Correct “is”' })).toBeNull()
    fireEvent.mouseUp(screen.getByText('is'))
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Correct “is”' }), { key: 'Enter' })
    expect(posts).toEqual([])
  })

  it('names a speaker', async () => {
    await correcting()
    fireEvent.click(screen.getByRole('button', { name: 'Speaker 2' }))
    const field = screen.getByRole('textbox', { name: 'Name for Speaker 2' })
    fireEvent.change(field, { target: { value: 'Anna' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Anna' })).toBeInTheDocument())
    expect(posts[0]).toEqual({ revision: 0, speakers: { 1: 'Anna' } })
  })

  it('replaces every match from the correct bar and can undo all', async () => {
    await correcting()
    fireEvent.change(screen.getByRole('textbox', { name: 'Words to replace' }), { target: { value: 'the' } })
    fireEvent.change(screen.getByRole('textbox', { name: 'Replace with' }), { target: { value: 'our' } })
    fireEvent.click(screen.getByRole('button', { name: 'Replace 2 matches' }))
    await waitFor(() => expect(screen.getByText('2 corrections')).toBeInTheDocument())
    expect(posts[0].edits).toEqual([
      { start: 2, end: 3, text: 'our' },
      { start: 4, end: 5, text: 'our' },
    ])
    fireEvent.click(screen.getByRole('button', { name: 'Undo all' }))
    fireEvent.click(screen.getByRole('button', { name: 'Undo all corrections?' }))
    await waitFor(() => expect(screen.getByText('No corrections yet')).toBeInTheDocument())
    expect(posts[1]).toEqual({ revision: 1, revert_all: true })
  })

  it('reloads when the transcript was changed elsewhere', async () => {
    await correcting()
    stale = true
    fireEvent.mouseUp(screen.getByText('is'))
    const field = screen.getByRole('textbox', { name: 'Correct “is”' })
    fireEvent.change(field, { target: { value: 'was' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    expect(await screen.findByRole('alert')).toHaveTextContent('changed elsewhere')
  })

  it('highlights a citation on a corrected phrase', async () => {
    saved = { revision: 1, edits: [{ start: 4, end: 6, text: 'The retainer' }], speakers: {}, updated_at: 'now' }
    const { ref } = await open()
    act(() => ref.current!.highlight([{ location: loc(5, 6, 61_300, 61_800), label: '1' }]))
    expect(screen.getByText('The retainer')).toHaveClass('ad-aud-hit')
  })

  it('reports an error when the transcript cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 404 })))
    const states: ViewerState[] = []
    render(<AudioViewer src="/api/documents/d1/file" renditions="/r" format="audio" ref={createRef()} onState={(s) => states.push(s)} />)
    await waitFor(() => expect(states[states.length - 1]).toEqual({ status: 'error', message: 'The transcript could not be loaded.' }))
  })
})
