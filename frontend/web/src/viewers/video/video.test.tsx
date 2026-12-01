import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { act, createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FileIcon } from '../../components/FileIcon'
import type { VideoLocation } from '../../lib/api'
import { audioRegions, videoFrames, type TranscriptDoc } from '../audio/audio'
import type { ViewerHandle, ViewerState } from '../core/contract'
import { adapters, usesRenditions } from '../core/registry'
import { cell, fit, sceneAt, type FramesDoc } from './video'
import VideoViewer from './VideoViewer'

// Shapes written by backend/extraction/formats/video/extractor.py.
const transcript: TranscriptDoc = {
  duration: 12_000,
  speakers: 2,
  language: 'en',
  low: 0.7,
  peaks_per_s: 10,
  peaks: Array.from({ length: 120 }, (_, i) => i % 100),
  paragraphs: [
    { speaker: 0, words: [['Revenue', 500, 900, 0.99], ['grew.', 950, 1400, 0.98]] },
    { speaker: 1, words: [['Approve', 6_500, 7_000, 0.96], ['Hull.', 7_100, 7_600, 0.9]] },
  ],
}
const frames: FramesDoc = {
  duration: 12_000,
  width: 1280,
  height: 720,
  thumb: [256, 144],
  cols: 2,
  scenes: [
    { start: 0, end: 6_000, title: 'Revenue' },
    { start: 6_000, end: 12_000, title: 'Next steps' },
  ],
}
const onScreen: VideoLocation = {
  kind: 'video',
  regions: [],
  frames: [{ index: 2, start_ms: 6_000, end_ms: 12_000, rects: [[0.1, 0.2, 0.5, 0.3]] }],
}
const spoken: VideoLocation = {
  kind: 'video',
  regions: [{ start_ms: 6_500, end_ms: 7_600, word_start: 2, word_end: 4 }],
  frames: [],
  speaker: 'Speaker 2',
}

let body: { transcript: TranscriptDoc; frames: FramesDoc }
const reply = (b: unknown) => new Response(JSON.stringify(b), { status: 200 })
beforeEach(() => {
  body = { transcript, frames }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/corrections')
        ? reply({ revision: 0, edits: [], speakers: {}, updated_at: null })
        : reply(url.endsWith('frames.json') ? body.frames : body.transcript),
    ),
  )
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(async () => undefined)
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
  const view = render(<VideoViewer src="/api/documents/d1/file" renditions="/r" format="video" ref={ref} onState={(s) => states.push(s)} />)
  await waitFor(() => expect(states[states.length - 1]?.status).toBe('ready'))
  const video = view.container.querySelector('video')!
  const at = (ms: number) =>
    act(() => {
      video.currentTime = ms / 1000
      video.dispatchEvent(new Event('timeupdate'))
    })
  return { ref, video, view, at, last: () => states[states.length - 1] }
}

describe('helpers', () => {
  it('finds the scene on screen at a time', () => {
    expect([-1, 0, 5_999, 6_000, 11_000].map((ms) => sceneAt(frames.scenes, ms))).toEqual([-1, 0, 0, 1, 1])
  })

  it('fits the picture inside the stage', () => {
    expect(fit(800, 600, 1280, 720)).toEqual([800, 450])
    expect(fit(800, 300, 1280, 720)).toEqual([533, 300])
    expect(fit(0, 300, 1280, 720)).toEqual([0, 0])
  })

  it('shows one sprite cell per scene', () => {
    const c = cell(frames, '/r/frames.webp', 1, 128)
    expect(c).toMatchObject({ width: 128, height: 72, backgroundSize: '256px auto', backgroundPosition: '-128px 0px' })
  })

  it('reads speech regions and scenes from a video location', () => {
    expect(audioRegions(spoken)).toHaveLength(1)
    expect(videoFrames(onScreen)[0].index).toBe(2)
    expect(videoFrames(spoken)).toEqual([])
  })

  it('is registered for the video format, waits for its renditions, and has its icon', () => {
    expect(adapters.video).toBeDefined()
    expect(usesRenditions.has('video')).toBe(true)
    render(<FileIcon format="video" filename="call.mov" />)
    expect(screen.getByText('MOV')).toBeTruthy()
  })
})

describe('VideoViewer', () => {
  it('plays the MP4 rendition above the transcript and a strip of scenes, offering Watch and Correct', async () => {
    const { video, last } = await open()
    expect(video.getAttribute('src')).toBe('/r/video.mp4')
    expect(video.getAttribute('poster')).toBe('/r/poster.webp')
    expect(screen.getByText('Revenue')).toBeTruthy() // a transcript word
    expect(screen.getByRole('list', { name: 'Scenes' }).querySelectorAll('button')).toHaveLength(2)
    expect(last().modes?.map((m) => m.label)).toEqual(['Watch', 'Correct'])
  })

  it('shows cited on-screen text boxed over its scene, paused there', async () => {
    const { ref, video, view, at } = await open()
    act(() => ref.current!.highlight([{ location: onScreen, label: '1' }]))
    act(() => ref.current!.navigateTo(onScreen))
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled()
    expect(video.currentTime * 1000).toBe(6_400) // just past the cut into the scene
    await at(6_400)
    const mark = view.container.querySelector('.ad-vid-frame .ad-hl:not(.ad-pin)') as HTMLElement
    expect(mark.style.left).toBe('10%')
    expect(view.container.querySelector('.ad-vid-frame .ad-pin')?.textContent).toBe('1')
    expect(view.container.querySelector('[data-scene="1"]')?.hasAttribute('data-cited')).toBe(true)
    await at(1_000) // another scene: the box goes, the citation stays on the strip
    expect(view.container.querySelector('.ad-vid-frame .ad-hl')).toBeNull()
    expect(view.container.querySelector('[data-scene="0"]')?.hasAttribute('data-now')).toBe(true)
  })

  it('marks a vision description with the dashed AI edge', async () => {
    const { ref, view, at } = await open()
    const whole: VideoLocation = { ...onScreen, frames: [{ ...onScreen.frames[0], rects: [[0, 0, 1, 1]] }] }
    act(() => ref.current!.highlight([{ location: whole, ai: true }]))
    await at(7_000)
    const mark = view.container.querySelector('.ad-vid-frame .ad-hl') as HTMLElement
    expect(mark.dataset.ai).toBe('true')
    expect(mark.hasAttribute('data-frame')).toBe(true)
  })

  it('cites speech in the transcript as audio does', async () => {
    const { ref, video, view } = await open()
    act(() => ref.current!.highlight([{ location: spoken, label: '2' }]))
    act(() => ref.current!.navigateTo(spoken))
    expect(video.currentTime * 1000).toBe(6_500)
    expect([...view.container.querySelectorAll('.ad-aud-hit')].map((e) => e.textContent)).toEqual(['Approve', 'Hull.'])
  })

  it('seeks to a scene from the strip', async () => {
    const { video } = await open()
    fireEvent.click(screen.getByRole('listitem', { name: /Next steps, at 0:06/ }))
    expect(video.currentTime * 1000).toBe(6_000)
  })

  it('says when a video has no speech', async () => {
    body = { transcript: { ...transcript, speakers: 0, peaks: [], paragraphs: [] }, frames }
    const { view } = await open()
    expect(screen.getByText('No speech was found in this video.')).toBeTruthy()
    expect(view.container.querySelector('.ad-aud-wave')?.hasAttribute('data-empty')).toBe(true)
  })
})
