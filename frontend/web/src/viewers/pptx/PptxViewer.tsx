import { ChevronLeft, ChevronRight, EyeOff, Expand, MessageSquare, PanelBottomClose, PanelBottomOpen, Shrink, StickyNote, Table2 } from 'lucide-react'
import { Tooltip } from '../../components/ui/Tooltip'
import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode } from 'react'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import type { PptxRegion, Rect, SourceLocation } from '../../lib/api'
import type { Highlight, ViewerProps } from '../core/contract'
import {
  citedSlides,
  cssBox,
  dataShapes,
  fetchDeck,
  fitScale,
  inCells,
  pptxRegions,
  searchDeck,
  sections,
  slideName,
  slideRects,
  swipe,
  tabFor,
  type Deck,
  type DeckShape,
  type DeckSlide,
  type Match,
  type Mode,
  type Tab,
} from './pptx'
import './pptx.css'

/**
 * A deck one slide at a time: the LibreOffice render (slides.pdf) drawn by pdf.js, or slides laid out from deck.json
 * when there is no render. `<` / `>` paddles, keys and swipes turn slides; the filmstrip, scrubber and grid mark
 * cited slides; notes, chart/table data and comments sit in the panel under the slide (ADR-0012).
 */
const MODES = [
  { id: 'slides', label: 'Slides' },
  { id: 'grid', label: 'Grid' },
  { id: 'outline', label: 'Outline' },
]
const PANEL_KEY = 'everydoc.pptxPanel'
const STRIP_W = 152

type Pdf = PDFDocumentProxy

export default function PptxViewer({ renditions, ref, onState }: ViewerProps) {
  const [deck, setDeck] = useState<Deck | null>(null)
  const [pdf, setPdf] = useState<Pdf | null>(null)
  const [loadError, setError] = useState<string | null>(null)
  const error = renditions ? loadError : 'This presentation has no viewer files. Upload it again to view it.'
  const [current, setCurrent] = useState(1)
  const [dir, setDir] = useState<1 | -1>(1)
  const [mode, setMode] = useState<Mode>('slides')
  const [tab, setTab] = useState<Tab>('notes')
  const [panel, setPanel] = useState(() => localStorage.getItem(PANEL_KEY) !== 'closed')
  const [zoom, setZoom] = useState<number | null>(null) // null = fit the stage
  const [stage, setStage] = useState({ w: 0, h: 0 })
  const [highlights, setHighlights] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; matches: Match[]; i: number } | null>(null)
  const findRef = useRef<{ query: string; matches: Match[]; i: number } | null>(null)
  const [full, setFull] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const stageRef = useRef<HTMLDivElement>(null)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })

  // Load deck.json, then the render if there is one (pdf.js only loads for rendered decks).
  useEffect(() => {
    if (!renditions) return
    const ctl = new AbortController()
    let task: { destroy(): Promise<void> } | null = null
    fetchDeck(`${renditions}/deck.json`, ctl.signal)
      .then(async (d) => {
        setDeck(d)
        if (!d.rendered) return
        const pdfjs = await import('pdfjs-dist')
        const { default: worker } = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
        pdfjs.GlobalWorkerOptions.workerSrc = worker
        if (ctl.signal.aborted) return
        const loading = pdfjs.getDocument({ url: `${renditions}/slides.pdf`, rangeChunkSize: 256 * 1024 })
        task = loading
        const doc = await loading.promise
        if (!ctl.signal.aborted) setPdf(doc)
      })
      .catch((e: Error) => {
        if (!ctl.signal.aborted) setError(e.message || 'The presentation could not be displayed.')
      })
    return () => {
      ctl.abort()
      void task?.destroy()
    }
  }, [renditions])

  // Stage size drives the fit scale.
  useEffect(() => {
    const el = stageRef.current
    if (!el) return
    const measure = () => setStage({ w: el.clientWidth, h: el.clientHeight })
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [deck, mode, panel, full])

  const count = deck?.slides.length ?? 0
  const fit = deck ? fitScale(deck, stage.w - 2 * 56, stage.h - 24) : 1
  const scale = zoom ?? fit

  useEffect(() => {
    if (error) onStateRef.current({ status: 'error', message: error })
    else if (!deck) onStateRef.current({ status: 'loading' })
    else onStateRef.current({ status: 'ready', page: current, pages: count, scale, modes: MODES, mode })
  }, [deck, error, current, count, scale, mode])

  const go = useCallback(
    (n: number) => {
      if (!count) return
      const next = Math.min(count, Math.max(1, n))
      setCurrent((c) => {
        if (next !== c) setDir(next > c ? 1 : -1)
        return next
      })
    },
    [count],
  )

  const cited = useMemo(() => citedSlides(highlights), [highlights])
  const regionsOn = (n: number) =>
    highlights.flatMap((h) => pptxRegions(h.location).filter((r) => r.slide === n).map((r) => ({ r, h })))

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      const regions = pptxRegions(location)
      const r = regions[regionIndex] ?? regions[0]
      if (!r) return
      setMode('slides')
      go(r.slide)
      const t = tabFor(r)
      if (t) {
        setTab(t)
        setPanel(true)
      }
    },
    highlight(hs) {
      setHighlights(hs)
    },
    clearHighlights() {
      setHighlights([])
    },
    search(query, previous = false) {
      if (!deck) return
      const f = findRef.current
      const matches = f && f.query === query ? f.matches : searchDeck(deck, query)
      let i = -1
      if (matches.length) {
        const fresh = !f || f.query !== query
        i = fresh ? Math.max(0, matches.findIndex((m) => m.slide >= current)) : (f.i + (previous ? -1 : 1) + matches.length) % matches.length
        const m = matches[i]
        setMode('slides')
        go(m.slide)
        if (m.where !== 'slide') {
          setTab(m.where)
          setPanel(true)
        }
      }
      findRef.current = { query, matches, i }
      setFind(findRef.current)
    },
    goToPage(page) {
      setMode('slides')
      go(page)
    },
    zoom(action) {
      if (action === 'fit-width' || action === 'fit-page') setZoom(null)
      else setZoom((z) => Math.min(4, Math.max(0.1, (z ?? fit) * (action === 'in' ? 1.2 : 1 / 1.2))))
    },
    setMode(m) {
      setMode(m as Mode)
    },
    // On the slide being shown, a drag draws an area (slide points, as citations use).
    areaSurface(target) {
      return mode === 'slides' ? target.closest<HTMLElement>('[data-ask-slide]') : null
    },
    captureArea(surface, box) {
      const slide = Number(surface.dataset.askSlide)
      if (!deck || !slide) return null
      const r = (v: number) => Math.round(v * 100) / 100
      const pts: Rect = [r(box[0] * deck.width), r(box[1] * deck.height), r(box[2] * deck.width), r(box[3] * deck.height)]
      return {
        location: { kind: 'pptx', regions: [{ slide, part: 'slide', box: pts, rects: [] }] },
        label: `slide ${slide}`,
        source: surface.querySelector('canvas') ?? undefined,
        crop: box,
      }
    },
    selectionLabel(node) {
      const slide = (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>('[data-slide], [data-ask-slide]')
      const n = slide?.dataset.slide ?? slide?.dataset.askSlide
      return n ? `slide ${n}` : `slide ${current}`
    },
  }))

  useEffect(() => {
    localStorage.setItem(PANEL_KEY, panel ? 'open' : 'closed')
  }, [panel])

  useEffect(() => {
    const onFs = () => setFull(document.fullscreenElement === rootRef.current)
    document.addEventListener('fullscreenchange', onFs)
    return () => document.removeEventListener('fullscreenchange', onFs)
  }, [])

  const onKey = (e: React.KeyboardEvent) => {
    if ((e.target as HTMLElement).closest('input, textarea, [contenteditable=true]') || mode !== 'slides') return
    const step: Record<string, number> = { ArrowRight: 1, PageDown: 1, ' ': 1, ArrowLeft: -1, PageUp: -1 }
    if (e.key in step) go(current + step[e.key])
    else if (e.key === 'Home') go(1)
    else if (e.key === 'End') go(count)
    else return
    e.preventDefault()
  }

  const drag = useRef<{ x: number; y: number } | null>(null)
  const pointer = {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.pointerType !== 'mouse') drag.current = { x: e.clientX, y: e.clientY }
    },
    onPointerUp: (e: React.PointerEvent) => {
      const d = drag.current
      drag.current = null
      if (d) {
        const s = swipe(e.clientX - d.x, e.clientY - d.y)
        if (s) go(current + s)
      }
    },
  }

  if (!deck) return <div className="ad-viewer absolute inset-0" aria-busy={!error} />

  const slide = deck.slides[current - 1]
  const findHit = find && find.i >= 0 ? find.matches[find.i] : null
  const onSlide = regionsOn(current)
  const toggleFull = () => {
    if (document.fullscreenElement) void document.exitFullscreen()
    else void rootRef.current?.requestFullscreen?.()
  }

  return (
    <div
      ref={rootRef}
      className="ad-viewer ad-deck absolute inset-0 flex min-h-0"
      data-full={full || undefined}
      tabIndex={0}
      onKeyDown={onKey}
      aria-label="Presentation"
      aria-roledescription="slide deck"
    >
      {mode === 'slides' && (
        <Filmstrip deck={deck} pdf={pdf} current={current} cited={cited} onPick={go} />
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        {mode === 'slides' && (
          <>
            <div ref={stageRef} className="ad-stage relative min-h-0 flex-1 overflow-auto" {...pointer}>
              <div className="flex min-h-full min-w-max items-center justify-center px-14 py-3">
                <div
                  key={current}
                  className="ad-slide-in relative"
                  data-dir={dir}
                  data-ask-slide={current}
                  style={{ width: deck.width * scale, height: deck.height * scale }}
                  role="group"
                  aria-roledescription="slide"
                  aria-label={`${slideName(slide)}, ${current} of ${count}`}
                >
                  <SlideView deck={deck} slide={slide} pdf={pdf} scale={scale} />
                  {onSlide.map(({ r, h }, k) => (
                    <Marks key={k} region={r} scale={scale} label={k === 0 ? h.label : undefined} low={h.lowConfidence} />
                  ))}
                  {findHit?.slide === current && findHit.where === 'slide' && (
                    <FindMark slide={slide} shape={findHit.shape} scale={scale} />
                  )}
                </div>
              </div>
              <Tooltip content="Previous slide (←)" className="contents">
              <button className="ad-paddle" data-side="left" onClick={() => go(current - 1)} disabled={current <= 1} aria-label="Previous slide">
                <ChevronLeft size={22} strokeWidth={1.75} />
              </button>
              </Tooltip>
              <Tooltip content="Next slide (→)" className="contents">
              <button className="ad-paddle" data-side="right" onClick={() => go(current + 1)} disabled={current >= count} aria-label="Next slide">
                <ChevronRight size={22} strokeWidth={1.75} />
              </button>
              </Tooltip>
            </div>
            <Caption deck={deck} slide={slide} full={full} onFull={toggleFull} panel={panel} onPanel={() => setPanel((p) => !p)} />
            <Scrubber deck={deck} current={current} cited={cited} onPick={go} />
            {panel && !full && (
              <Panel
                slide={slide}
                tab={tab}
                onTab={setTab}
                regions={onSlide.map((x) => x.r)}
                find={findHit?.slide === current ? find?.query : undefined}
              />
            )}
          </>
        )}
        {mode === 'grid' && (
          <GridView
            deck={deck}
            pdf={pdf}
            current={current}
            cited={cited}
            onPick={(n) => {
              go(n)
              setMode('slides')
            }}
          />
        )}
        {mode === 'outline' && <OutlineView deck={deck} current={current} highlights={highlights} />}
      </div>
    </div>
  )
}

// --- slide drawing ---------------------------------------------------------------------------------------------

/** One slide: the render on a canvas, or the deck.json layout when there is no render. */
function SlideView({ deck, slide, pdf, scale }: { deck: Deck; slide: DeckSlide; pdf: Pdf | null; scale: number }) {
  if (pdf) return <PdfPage pdf={pdf} page={slide.index} scale={scale} label={slideName(slide)} />
  return <LayoutSlide deck={deck} slide={slide} scale={scale} />
}

let queue: Promise<unknown> = Promise.resolve()
/** Renders run one at a time: thumbnails never starve the slide being read. */
const serial = <T,>(job: () => Promise<T>): Promise<T> => {
  const next = queue.then(job, job)
  queue = next.catch(() => undefined)
  return next
}

function PdfPage({ pdf, page, scale, label, lazy = false }: { pdf: Pdf; page: number; scale: number; label: string; lazy?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [visible, setVisible] = useState(!lazy || typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    if (visible || !canvas.current) return
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && setVisible(true), { rootMargin: '200px' })
    io.observe(canvas.current)
    return () => io.disconnect()
  }, [visible])
  useEffect(() => {
    if (!visible) return
    let task: RenderTask | null = null
    let dead = false
    const run = async () => {
      const p = await pdf.getPage(page)
      if (dead || !canvas.current) return
      const dpr = Math.min(2, window.devicePixelRatio || 1)
      const vp = p.getViewport({ scale: scale * dpr })
      const c = canvas.current
      c.width = Math.round(vp.width)
      c.height = Math.round(vp.height)
      task = p.render({ canvas: c, viewport: vp })
      await task.promise.catch(() => undefined)
    }
    void (lazy ? serial(run) : run())
    return () => {
      dead = true
      task?.cancel()
    }
  }, [pdf, page, scale, visible, lazy])
  return <canvas ref={canvas} className="ad-slide-canvas" aria-label={label} role="img" />
}

const PT = { title: 30, text: 17, smartart: 15, table: 13 }

/** A slide laid out from deck.json: frames, text and tables where the deck puts them (no render available). */
function LayoutSlide({ deck, slide, scale }: { deck: Deck; slide: DeckSlide; scale: number }) {
  return (
    <div className="ad-layout-slide" style={{ width: deck.width * scale, height: deck.height * scale }}>
      {slide.shapes.map((sh) => {
        const [x0, y0, x1, y1] = sh.box
        const style = {
          left: x0 * scale,
          top: y0 * scale,
          width: (x1 - x0) * scale,
          height: (y1 - y0) * scale,
          transform: sh.rot ? `rotate(${sh.rot}deg)` : undefined,
        }
        return (
          <div key={sh.id} className="ad-shape" data-kind={sh.kind} style={style}>
            <ShapeBody shape={sh} scale={scale} />
          </div>
        )
      })}
    </div>
  )
}

function ShapeBody({ shape: sh, scale }: { shape: DeckShape; scale: number }) {
  if (sh.kind === 'picture') return <span className="ad-shape-alt">{sh.alt}</span>
  if (sh.kind === 'table') return <MiniTable rows={sh.rows} size={PT.table * scale} />
  if (sh.kind === 'chart') return <MiniChart shape={sh} scale={scale} />
  if (sh.kind === 'smartart')
    return (
      <ol className="ad-shape-flow" style={{ fontSize: PT.smartart * scale }}>
        {sh.paras.map((p, i) => (
          <li key={i}>{p}</li>
        ))}
      </ol>
    )
  const size = (sh.kind === 'title' ? PT.title : PT.text) * scale
  return (
    <div style={{ fontSize: size }} className={sh.kind === 'title' ? 'ad-shape-title' : 'ad-shape-text'}>
      {sh.paras.map((p, i) => (
        <p key={i} style={{ paddingLeft: `${(sh.levels[i] ?? 0) * 1.4}em` }} data-bullet={sh.kind === 'text' && sh.paras.length > 1 ? '' : undefined}>
          {p}
        </p>
      ))}
    </div>
  )
}

function MiniTable({ rows, size }: { rows: string[][]; size: number }) {
  return (
    <table className="ad-shape-table" style={{ fontSize: size }}>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {r.map((c, k) => (i === 0 ? <th key={k}>{c}</th> : <td key={k}>{c}</td>))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Fallback chart: grouped columns from the chart's cached data (the render, when present, is the real chart). */
function MiniChart({ shape, scale }: { shape: DeckShape; scale: number }) {
  const [head, ...data] = shape.rows
  const series = head.slice(1)
  const values = data.map((r) => r.slice(1).map((v) => Number(v.replace(/[^0-9.-]/g, '')) || 0))
  const max = Math.max(1, ...values.flat())
  const groupW = 100 / Math.max(1, data.length)
  const barW = (groupW * 0.7) / Math.max(1, series.length)
  return (
    <figure className="ad-shape-chart" style={{ fontSize: 12 * scale }}>
      {shape.title && <figcaption>{shape.title}</figcaption>}
      <svg viewBox="0 0 100 60" preserveAspectRatio="none" aria-hidden>
        {values.map((vs, i) =>
          vs.map((v, k) => (
            <rect key={`${i}-${k}`} x={i * groupW + groupW * 0.15 + k * barW} y={60 - (v / max) * 56} width={barW * 0.9} height={(v / max) * 56} data-series={k % 4} />
          )),
        )}
      </svg>
      <div className="ad-shape-chart-axis">
        {data.map((r, i) => (
          <span key={i}>{r[0]}</span>
        ))}
      </div>
    </figure>
  )
}

/** Evidence on the slide: the cited words (or the shape's frame) washed, with the citation's number pinned. */
function Marks({ region, scale, label, low }: { region: PptxRegion; scale: number; label?: string; low?: boolean }) {
  const rects = slideRects(region)
  if (!rects.length) return null
  const first = cssBox(rects[0], scale)
  const frame = !region.rects.length
  return (
    <>
      {rects.map((r, i) => {
        const b = cssBox(r, scale)
        return <div key={i} className="ad-hl" data-frame={frame || undefined} data-low={String(!!low)} style={{ left: b.left, top: b.top, width: b.width, height: b.height }} />
      })}
      {label && (
        // Above the cited words (slides are dense: beside them it would cover the neighbouring text); inside if no room.
        <div className="ad-hl ad-pin" data-low={String(!!low)} style={{ left: Math.max(2, first.left - 4), top: first.top >= 26 ? first.top - 26 : first.top + first.height + 4 }}>
          {label}
        </div>
      )}
    </>
  )
}

function FindMark({ slide, shape, scale }: { slide: DeckSlide; shape?: number; scale: number }) {
  const sh = slide.shapes.find((s) => s.id === shape)
  if (!sh) return null
  const b = cssBox(sh.box, scale, 3)
  return <div className="ad-find" style={{ left: b.left, top: b.top, width: b.width, height: b.height }} aria-hidden />
}

// --- chrome around the slide -----------------------------------------------------------------------------------

function Filmstrip({ deck, pdf, current, cited, onPick }: { deck: Deck; pdf: Pdf | null; current: number; cited: Map<number, string>; onPick: (n: number) => void }) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    list.current?.querySelector(`[data-slide="${current}"]`)?.scrollIntoView?.({ block: 'nearest' })
  }, [current])
  const starts = new Map(sections(deck).map((s) => [s.first, s.name]))
  const thumb = (STRIP_W - 40) / deck.width
  return (
    <nav className="ad-strip max-md:hidden" style={{ width: STRIP_W }} aria-label="Slides">
      <ol ref={list}>
        {deck.slides.map((s) => (
          <li key={s.index}>
            {starts.has(s.index) && <p className="ad-strip-section">{starts.get(s.index)}</p>}
            <button
              data-slide={s.index}
              aria-current={s.index === current ? 'true' : undefined}
              data-hidden={s.hidden || undefined}
              onClick={() => onPick(s.index)}
              className="ad-strip-item"
              aria-label={slideName(s) + (s.hidden ? ', hidden' : '') + (cited.has(s.index) ? ', has evidence' : '')}
              title={slideName(s) + (s.hidden ? ' (hidden in the slide show)' : '')}
            >
              <span className="ad-strip-num" aria-hidden>{s.index}</span>
              <span className="ad-strip-thumb" aria-hidden style={{ width: deck.width * thumb, height: deck.height * thumb }}>
                {pdf ? <PdfPage pdf={pdf} page={s.index} scale={thumb} label={slideName(s)} lazy /> : <LayoutSlide deck={deck} slide={s} scale={thumb} />}
                {s.hidden && <EyeOff className="ad-strip-eye" size={12} aria-label="Hidden slide" />}
                {cited.has(s.index) && <span className="ad-strip-cite">{cited.get(s.index)}</span>}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </nav>
  )
}

function Caption({ deck, slide, full, onFull, panel, onPanel }: { deck: Deck; slide: DeckSlide; full: boolean; onFull: () => void; panel: boolean; onPanel: () => void }) {
  const notes: ReactNode[] = []
  if (slide.hidden) notes.push(<span key="h" className="ad-tag"><EyeOff size={12} aria-hidden /> Hidden in the slide show</span>)
  if (!deck.rendered) notes.push(<span key="r" className="ad-tag" title="The slide preview couldn’t be rendered, so slides are laid out from the file’s text.">Simplified layout</span>)
  else if (slide.unmatched) notes.push(<span key="u" className="ad-tag" data-tone="warn" title="Some text on this slide didn’t appear in the preview (often a missing font). Citations still point at the right shape.">Some text may look different</span>)
  return (
    <div className="ad-caption">
      <p className="min-w-0 truncate">
        <span className="tabular-nums text-muted">{slide.index}</span>
        <span className="ml-2 text-fg">{slide.title || 'Untitled slide'}</span>
      </p>
      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        {notes}
        <Tooltip content={panel ? 'Hide notes panel' : 'Show notes panel'}>
          <button className="ad-icon-btn" onClick={onPanel} aria-pressed={panel} aria-label={panel ? 'Hide notes panel' : 'Show notes panel'}>
            {panel ? <PanelBottomClose size={15} /> : <PanelBottomOpen size={15} />}
          </button>
        </Tooltip>
        <Tooltip content={full ? 'Exit full screen (Esc)' : 'Full screen'}>
          <button className="ad-icon-btn" onClick={onFull} aria-label={full ? 'Exit full screen' : 'Full screen'}>
            {full ? <Shrink size={15} /> : <Expand size={15} />}
          </button>
        </Tooltip>
      </div>
    </div>
  )
}

function Scrubber({ deck, current, cited, onPick }: { deck: Deck; current: number; cited: Map<number, string>; onPick: (n: number) => void }) {
  const [hover, setHover] = useState<number | null>(null)
  const track = useRef<HTMLDivElement>(null)
  const at = (clientX: number) => {
    const r = track.current!.getBoundingClientRect()
    return Math.min(deck.slides.length, Math.max(1, Math.ceil(((clientX - r.left) / Math.max(1, r.width)) * deck.slides.length)))
  }
  const shown = hover != null ? deck.slides[hover - 1] : null
  return (
    <div className="ad-scrub">
      <div
        ref={track}
        className="ad-scrub-track"
        role="slider"
        tabIndex={-1}
        aria-label="Slide"
        aria-valuemin={1}
        aria-valuemax={deck.slides.length}
        aria-valuenow={current}
        aria-valuetext={slideName(deck.slides[current - 1])}
        onPointerMove={(e) => setHover(at(e.clientX))}
        onPointerLeave={() => setHover(null)}
        onPointerDown={(e) => {
          ;(e.target as HTMLElement).setPointerCapture?.(e.pointerId)
          onPick(at(e.clientX))
        }}
        onPointerUp={(e) => (e.target as HTMLElement).releasePointerCapture?.(e.pointerId)}
      >
        {deck.slides.map((s) => (
          <span key={s.index} className="ad-scrub-seg" data-on={s.index <= current || undefined} data-hidden={s.hidden || undefined}>
            {cited.has(s.index) && <i className="ad-scrub-cite" />}
          </span>
        ))}
      </div>
      {shown && (
        <p className="ad-scrub-tip" style={{ left: `${((hover! - 0.5) / deck.slides.length) * 100}%` }}>
          {slideName(shown)}
        </p>
      )}
    </div>
  )
}

/** Text with a wash over [start, end) and every case-insensitive `find` match. */
function Marked({ text, start, end, find }: { text: string; start?: number | null; end?: number | null; find?: string }) {
  const marks: [number, number, string][] = []
  if (start != null && end != null && end > start) marks.push([start, end, 'evidence'])
  if (find) {
    const lower = text.toLocaleLowerCase()
    const q = find.toLocaleLowerCase()
    for (let i = lower.indexOf(q); q && i >= 0; i = lower.indexOf(q, i + q.length)) marks.push([i, i + q.length, 'find'])
  }
  if (!marks.length) return <>{text}</>
  marks.sort((a, b) => a[0] - b[0])
  const out: ReactNode[] = []
  let at = 0
  marks.forEach(([a, b, kind], k) => {
    if (a < at) return
    out.push(text.slice(at, a), <mark key={k} className="ad-mark-inline" data-kind={kind}>{text.slice(a, b)}</mark>)
    at = b
  })
  out.push(text.slice(at))
  return <>{out}</>
}

function Panel({ slide, tab, onTab, regions, find }: { slide: DeckSlide; tab: Tab; onTab: (t: Tab) => void; regions: PptxRegion[]; find?: string }) {
  const tables = dataShapes(slide)
  const tabs: { id: Tab; label: string; icon: ReactNode; n: number }[] = [
    { id: 'notes', label: 'Notes', icon: <StickyNote size={14} />, n: slide.notes ? 1 : 0 },
    { id: 'data', label: 'Data', icon: <Table2 size={14} />, n: tables.length },
    { id: 'comments', label: 'Comments', icon: <MessageSquare size={14} />, n: slide.comments.length },
  ]
  const noteMark = regions.find((r) => r.part === 'notes')
  const evidence = (part: string) => regions.some((r) => tabFor(r) === part)
  return (
    <section className="ad-panel" aria-label="Slide details">
      <div role="tablist" className="ad-panel-tabs">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => onTab(t.id)} className="ad-panel-tab" data-empty={!t.n || undefined}>
            {t.icon}
            {t.label}
            {t.id !== 'notes' && t.n > 0 && <span className="tabular-nums text-muted">{t.n}</span>}
            {evidence(t.id) && <i className="ad-panel-dot" aria-label="has evidence" />}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="ad-panel-body">
        {tab === 'notes' &&
          (slide.notes ? (
            <p className="ad-notes">
              <Marked text={slide.notes} start={noteMark?.char_start} end={noteMark?.char_end} find={find} />
            </p>
          ) : (
            <p className="text-muted">No speaker notes on this slide.</p>
          ))}
        {tab === 'data' &&
          (tables.length ? (
            tables.map((sh) => {
              const cells = regions.find((r) => r.shape === sh.id && r.cells?.length)?.cells
              return (
                <figure key={sh.id} className="ad-data">
                  <figcaption>
                    {sh.kind === 'chart' ? (sh.title || 'Chart') + ' (chart data)' : 'Table'}
                  </figcaption>
                  <div className="overflow-x-auto">
                    <table>
                      <tbody>
                        {sh.rows.map((row, i) => (
                          <tr key={i}>
                            {row.map((c, k) => {
                              const Cell = i === 0 ? 'th' : 'td'
                              return (
                                <Cell key={k} data-hit={inCells(cells, i + 1, k) || undefined}>
                                  {find ? <Marked text={c} find={find} /> : c}
                                </Cell>
                              )
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </figure>
              )
            })
          ) : (
            <p className="text-muted">No tables or charts on this slide.</p>
          ))}
        {tab === 'comments' &&
          (slide.comments.length ? (
            <ul className="ad-comments">
              {slide.comments.map((c, k) => {
                const mark = regions.find((r) => r.part === 'comment' && r.comment === k)
                return (
                  <li key={k} data-hit={mark ? true : undefined}>
                    <p className="ad-comment-head">
                      <span className="font-medium text-fg">{c.author || 'Unknown author'}</span>
                      {c.date && <time className="text-muted">{c.date.slice(0, 10)}</time>}
                    </p>
                    <p>
                      <Marked text={c.text} start={mark?.char_start} end={mark?.char_end} find={find} />
                    </p>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p className="text-muted">No comments on this slide.</p>
          ))}
      </div>
    </section>
  )
}

function GridView({ deck, pdf, current, cited, onPick }: { deck: Deck; pdf: Pdf | null; current: number; cited: Map<number, string>; onPick: (n: number) => void }) {
  const w = 220
  const scale = w / deck.width
  return (
    <div className="ad-grid-deck min-h-0 flex-1 overflow-auto" role="list" aria-label="All slides">
      {deck.slides.map((s) => (
        <button
          key={s.index}
          role="listitem"
          className="ad-grid-slide"
          aria-label={slideName(s) + (s.hidden ? ', hidden' : '') + (cited.has(s.index) ? ', has evidence' : '')}
          aria-current={s.index === current ? 'true' : undefined}
          data-hidden={s.hidden || undefined}
          onClick={() => onPick(s.index)}
        >
          <span className="ad-strip-thumb" aria-hidden style={{ width: w, height: deck.height * scale }}>
            {pdf ? <PdfPage pdf={pdf} page={s.index} scale={scale} label={slideName(s)} lazy /> : <LayoutSlide deck={deck} slide={s} scale={scale} />}
            {s.hidden && <EyeOff className="ad-strip-eye" size={13} aria-label="Hidden slide" />}
            {cited.has(s.index) && <span className="ad-strip-cite">{cited.get(s.index)}</span>}
          </span>
          <span className="ad-grid-label">
            <span className="tabular-nums text-muted">{s.index}</span> {s.title || 'Untitled slide'}
          </span>
        </button>
      ))}
    </div>
  )
}

/** Every slide's text in reading order: for screen readers, small screens and skimming. */
function OutlineView({ deck, current, highlights }: { deck: Deck; current: number; highlights: Highlight[] }) {
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    root.current?.querySelector(`[data-slide="${current}"]`)?.scrollIntoView?.({ block: 'start' })
  }, [current])
  const citedShapes = new Set(highlights.flatMap((h) => pptxRegions(h.location).map((r) => `${r.slide}:${r.shape}`)))
  return (
    <div ref={root} className="ad-outline min-h-0 flex-1 overflow-auto">
      <div className="ad-outline-page">
        {deck.slides.map((s) => (
          <article key={s.index} data-slide={s.index} data-hidden={s.hidden || undefined}>
            <h2>
              <span className="tabular-nums text-muted">{s.index}</span> {s.title || 'Untitled slide'}
              {s.hidden && <span className="ad-tag"><EyeOff size={12} aria-hidden /> Hidden</span>}
            </h2>
            {s.shapes
              .filter((sh) => sh.kind !== 'title')
              .map((sh) => (
                <div key={sh.id} data-hit={citedShapes.has(`${s.index}:${sh.id}`) || undefined} className="ad-outline-shape">
                  {sh.kind === 'picture' && <p className="text-muted">Picture: {sh.alt}</p>}
                  {(sh.kind === 'table' || sh.kind === 'chart') && (
                    <>
                      {sh.title && <p className="font-medium">{sh.title}</p>}
                      <MiniTable rows={sh.rows} size={14} />
                    </>
                  )}
                  {(sh.kind === 'text' || sh.kind === 'smartart') &&
                    sh.paras.map((p, i) => (
                      <p key={i} style={{ paddingLeft: `${(sh.levels[i] ?? 0) * 1.25}em` }}>
                        {p}
                      </p>
                    ))}
                </div>
              ))}
            {s.notes && <p className="ad-outline-notes">Notes: {s.notes}</p>}
          </article>
        ))}
      </div>
    </div>
  )
}
