import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { clock } from '../audio/audio'
import { isFrame, joinLines, pct } from '../image/image'
import { cell, fit, sceneAt, type FrameMark, type FramesDoc } from './video'

const THUMB_W = 112 // scene strip thumbnail width, px

/** Playback time in ms, updated on the media element's time events (a few times a second). */
function useNow(mediaRef: RefObject<HTMLVideoElement | null>): [number, boolean] {
  const [now, setNow] = useState(0)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const v = mediaRef.current
    if (!v) return
    const sync = () => setNow(v.currentTime * 1000)
    const fail = () => setFailed(true)
    const events = ['timeupdate', 'seeked', 'loadedmetadata'] as const
    events.forEach((e) => v.addEventListener(e, sync))
    v.addEventListener('error', fail)
    return () => {
      events.forEach((e) => v.removeEventListener(e, sync))
      v.removeEventListener('error', fail)
    }
  }, [mediaRef])
  return [now, failed]
}

/** The picture, with cited on-screen text boxed over it while its scene shows. Playback controls, the scene strip and
 * the transcript belong to the shared MediaViewer. */
export function VideoStage({
  mediaRef,
  src,
  poster,
  frames,
  marks,
}: {
  mediaRef: RefObject<HTMLVideoElement | null>
  src: string
  poster?: string // the first scene, painted before any video data arrives
  frames: FramesDoc
  marks: FrameMark[]
}) {
  const stage = useRef<HTMLDivElement>(null)
  const [box, setBox] = useState<[number, number]>([0, 0])
  const [now, failed] = useNow(mediaRef)

  useEffect(() => {
    const el = stage.current
    if (!el) return
    const ro = new ResizeObserver(() => setBox([el.clientWidth, el.clientHeight]))
    ro.observe(el)
    setBox([el.clientWidth, el.clientHeight])
    return () => ro.disconnect()
  }, [])

  const shown = marks.filter((m) => now >= m.start_ms && now < m.end_ms)
  const [w, h] = fit(box[0], box[1], frames.width, frames.height)
  const toggle = () => {
    const v = mediaRef.current
    if (!v) return
    if (v.paused) void v.play().catch(() => undefined)
    else v.pause()
  }

  return (
    <div ref={stage} className="ad-vid-stage">
      <div className="ad-vid-frame" style={{ width: w, height: h }}>
        <video ref={mediaRef} src={src} poster={poster} preload="metadata" playsInline onClick={toggle} aria-label="Video" />
        <div className="ad-img-marks">
          {shown.map((m) =>
            joinLines(m.rects).map((rect, i) => (
              <div key={`${m.n}:${i}`}>
                <div className="ad-hl" data-low={m.low} data-ai={m.ai} data-frame={isFrame(rect) || undefined} style={pct(rect)} />
                {i === 0 && m.label && (
                  <div
                    className="ad-hl ad-pin"
                    data-low={m.low}
                    style={{ left: `max(4px, calc(${rect[0] * 100}% - 30px))`, top: `calc(${((rect[1] + rect[3]) / 2) * 100}% - 11px)` }}
                  >
                    {m.label}
                  </div>
                )}
              </div>
            )),
          )}
        </div>
      </div>
      {failed && <p className="ad-vid-failed">The video can’t be played here. The transcript and scenes are still available.</p>}
    </div>
  )
}

/** The video's scenes as thumbnails: the one on screen follows playback, cited ones carry their number, any seeks. */
export function SceneStrip({
  mediaRef,
  sprite,
  frames,
  marks,
  focus,
  seek,
}: {
  mediaRef: RefObject<HTMLVideoElement | null>
  sprite: string
  frames: FramesDoc
  marks: FrameMark[]
  focus: { index: number; seq: number } | null
  seek: (ms: number) => void
}) {
  const strip = useRef<HTMLDivElement>(null)
  const [now] = useNow(mediaRef)
  const current = sceneAt(frames.scenes, now)
  const cited = useMemo(() => new Map(marks.map((m) => [m.index, m])), [marks])

  // Keep the scene on screen (or a cited one just shown) in the middle of the strip.
  const target = focus && Math.abs(frames.scenes[focus.index - 1]?.start - now) < 2000 ? focus.index - 1 : current
  useEffect(() => {
    const s = strip.current
    const el = s?.querySelector<HTMLElement>(`[data-scene="${target}"]`)
    if (!s || !el) return
    const left = el.offsetLeft - (s.clientWidth - el.clientWidth) / 2
    if (Math.abs(s.scrollLeft - left) > el.clientWidth) s.scrollTo?.({ left, behavior: 'smooth' })
  }, [target, focus?.seq])

  if (!frames.scenes.length) return null
  return (
    <div ref={strip} className="ad-vid-strip" role="list" aria-label="Scenes">
      {frames.scenes.map((sc, i) => {
        const mark = cited.get(i + 1)
        const name = sc.title || `Scene ${i + 1}`
        return (
          <button
            key={i}
            type="button"
            role="listitem"
            className="ad-vid-scene"
            data-scene={i}
            data-now={i === current || undefined}
            data-cited={!!mark || undefined}
            data-low={mark?.low || undefined}
            onClick={() => seek(sc.start)}
            title={`${clock(sc.start)} · ${name}`}
            aria-label={`${name}, at ${clock(sc.start)}${mark ? ', cited' : ''}`}
            aria-current={i === current || undefined}
          >
            <span className="ad-vid-thumb" style={cell(frames, sprite, i, THUMB_W)} />
            <span className="ad-vid-at">
              {mark?.label && <b>{mark.label}</b>}
              {clock(sc.start)}
            </span>
          </button>
        )
      })}
    </div>
  )
}
