import { RotateCw } from 'lucide-react'
import { Tooltip } from '../../components/ui/Tooltip'
import { useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { Rect, SourceLocation } from '../../lib/api'
import type { Highlight, ViewerMode, ViewerProps } from '../core/contract'
import {
  fetchOcr,
  fitScale,
  imageRegions,
  inside,
  isFrame,
  joinLines,
  LOW,
  pct,
  searchOcr,
  shownSize,
  turned,
  uprightTurn,
  type Match,
  type Mode,
  type OcrDoc,
  type OcrPage,
} from './image'

const MODES: ViewerMode[] = [
  { id: 'image', label: 'Image' },
  { id: 'text', label: 'Text' },
]
const GUTTER = 48

/** Image viewer (M10): page images from renditions, an invisible OCR text layer for selection, evidence by percent
 * boxes (zoom never repaints), pages that OCR found sideways shown upright, and a Text view of what was recognised. */
export default function ImageViewer({ renditions, ref, onState }: ViewerProps) {
  const [doc, setDoc] = useState<OcrDoc | null>(null)
  const [loadError, setError] = useState<string | null>(null)
  const error = renditions ? loadError : 'This image has no viewer files. Upload it again to view it.'
  const [mode, setMode] = useState<Mode>('image')
  const [zoom, setZoom] = useState<number | null>(null) // null = fit width
  const [width, setWidth] = useState(0)
  const [turns, setTurns] = useState<Record<number, number>>({})
  const [highlights, setHighlights] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; matches: Match[]; i: number } | null>(null)
  const [target, setTarget] = useState<{ page: number; rect: Rect | null; seq: number } | null>(null)
  const [current, setCurrent] = useState(1)
  const [shown, setShown] = useState(false) // first page image decoded: only then is there something to show
  const scrollRef = useRef<HTMLDivElement>(null)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })

  useEffect(() => {
    if (!renditions) return
    const ctl = new AbortController()
    new Image().src = `${renditions}/page-1.webp` // start the first image while ocr.json loads; the <img> reuses it
    fetchOcr(`${renditions}/ocr.json`, ctl.signal).then(setDoc, (e: Error) => {
      if (!ctl.signal.aborted) setError(e.message || 'The image could not be displayed.')
    })
    return () => ctl.abort()
  }, [renditions])

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const measure = () => setWidth(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [doc])

  const turnOf = (p: OcrPage) => turns[p.page] ?? uprightTurn(p)
  const fit = doc ? fitScale(doc, Object.fromEntries(doc.pages.map((p) => [p.page, turnOf(p)])), Math.max(120, width - GUTTER)) : 1
  const scale = zoom ?? fit
  const count = doc?.pages.length ?? 0

  useEffect(() => {
    if (error) onStateRef.current({ status: 'error', message: error })
    else if (!doc || (!shown && mode === 'image')) onStateRef.current({ status: 'loading' })
    else onStateRef.current({ status: 'ready', page: current, pages: count, scale, modes: MODES, mode })
  }, [doc, error, shown, current, count, scale, mode])

  // Bring a cited (or found) rect ~30% down the viewport once it is laid out; DOM rects include the page's turn.
  useLayoutEffect(() => {
    const box = scrollRef.current
    if (!target || !box) return
    const el = box.querySelector<HTMLElement>(target.rect ? '[data-target]' : `[data-page="${target.page}"]`)
    if (!el) return
    const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top
    box.scrollTop += top - (target.rect ? box.clientHeight * 0.3 : 12)
  }, [target, mode, scale])

  const onScroll = () => {
    const box = scrollRef.current
    if (!box) return
    const mark = box.getBoundingClientRect().top + box.clientHeight / 3
    let n = 1
    box.querySelectorAll<HTMLElement>('[data-page]').forEach((el) => {
      if (el.getBoundingClientRect().top <= mark) n = Number(el.dataset.page)
    })
    setCurrent(n)
  }

  const show = (page: number, rect: Rect | null) => setTarget((t) => ({ page, rect, seq: (t?.seq ?? 0) + 1 }))

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      const regions = imageRegions(location)
      const r = regions[regionIndex] ?? regions[0]
      if (r) show(r.page, r.rects[0] ?? null)
    },
    highlight(hs) {
      setHighlights(hs)
    },
    clearHighlights() {
      setHighlights([])
    },
    search(query, previous = false) {
      if (!doc) return
      const fresh = !find || find.query !== query
      const matches = fresh ? searchOcr(doc, query) : find.matches
      let i = -1
      if (matches.length) {
        i = fresh ? Math.max(0, matches.findIndex((m) => m.page >= current)) : (find.i + (previous ? -1 : 1) + matches.length) % matches.length
        show(matches[i].page, matches[i].rect)
      }
      setFind({ query, matches, i })
    },
    goToPage(page) {
      if (page >= 1 && page <= count) show(page, null)
    },
    zoom(action) {
      if (action === 'fit-width' || action === 'fit-page') setZoom(null)
      else setZoom((z) => Math.min(6, Math.max(0.05, (z ?? fit) * (action === 'in' ? 1.2 : 1 / 1.2))))
    },
    setMode(m) {
      setMode(m as Mode)
    },
    // In the image view a drag draws an area over the page; the Text view selects text as usual.
    areaSurface(target) {
      return mode === 'image' ? target.closest<HTMLElement>('.ad-img-page') : null
    },
    captureArea(surface, box) {
      const page = doc?.pages.find((p) => p.page === Number(surface.dataset.page))
      if (!page) return null
      const turn = turnOf(page)
      const r4 = (v: number) => Math.round(v * 10_000) / 10_000
      const rect = turned(box, (360 - turn) % 360).map(r4) as Rect // the screen box, back in the image's own frame
      return {
        location: { kind: 'image', regions: [{ page: page.page, rects: [rect] }] },
        label: count > 1 ? `page ${page.page}` : 'the image',
        source: surface.querySelector('img') ?? undefined,
        crop: rect,
        turn,
      }
    },
    selectionLabel(node) {
      const page = (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>('[data-page]')?.dataset.page
      return page && count > 1 ? `page ${page}` : ''
    },
  }))

  // Cited rects per page, in the image frame (the Text view washes the words inside them).
  const cited = useMemo(() => {
    const byPage = new Map<number, Rect[]>()
    for (const h of highlights)
      for (const r of imageRegions(h.location)) byPage.set(r.page, [...(byPage.get(r.page) ?? []), ...r.rects])
    return byPage
  }, [highlights])

  if (!doc) return <div ref={scrollRef} className="ad-viewer absolute inset-0" />
  const found = find && find.i >= 0 ? find.matches[find.i] : null

  return (
    <div
      ref={scrollRef}
      onScroll={onScroll}
      className="ad-viewer ad-img absolute inset-0 overflow-auto"
      tabIndex={0}
      aria-label={count > 1 ? `Image, ${count} pages` : 'Image'}
    >
      {doc.pages.map((p) => {
        const targetRect = target?.page === p.page ? target.rect : null
        if (mode === 'text') return <TextPage key={p.page} page={p} count={count} marks={cited.get(p.page) ?? []} target={targetRect} />
        const turn = turnOf(p)
        const size = shownSize(p, turn, scale)
        return (
          <figure key={p.page} data-page={p.page} className="ad-img-page" style={{ width: size.w, height: size.h }}>
            <div
              className="ad-img-sheet"
              style={{ width: p.w * scale, height: p.h * scale, transform: `translate(-50%, -50%) rotate(${turn}deg)` }}
            >
              <img src={`${renditions}/${p.image}`} alt={count > 1 ? `Page ${p.page}` : 'The uploaded image'} draggable={false} decoding="async" loading={p.page > 2 ? 'lazy' : 'eager'} onLoad={p.page === 1 ? () => setShown(true) : undefined} onError={p.page === 1 ? () => setShown(true) : undefined} />
              <div className="ad-img-text" aria-hidden={mode !== 'image'}>
                {p.lines.map((line, i) => (
                  <span key={i} className="ad-img-line">
                    {line.words.map((w, j) => (
                      <span key={j} style={{ ...pct([w[2], w[3], w[4], w[5]]), fontSize: `${(w[5] - w[3]) * 82}cqh` }}>
                        {w[0] + ' '}
                      </span>
                    ))}
                  </span>
                ))}
              </div>
            </div>
            {/* Evidence in screen space: the bar, pin and line joins stay upright however the sheet is turned. */}
            <div className="ad-img-marks">
              {highlights.map((h, k) => {
                const rects = joinLines(
                  imageRegions(h.location).filter((r) => r.page === p.page).flatMap((r) => r.rects.map((x) => turned(x, turn))),
                )
                return rects.map((rect, i) => (
                  <div key={`${k}:${i}`}>
                    <div className="ad-hl" data-low={!!h.lowConfidence} data-ai={!!h.ai} data-frame={isFrame(rect) || undefined} style={pct(rect)} />
                    {i === 0 && h.label && (
                      <div className="ad-hl ad-pin" data-low={!!h.lowConfidence} style={{ left: `calc(${rect[0] * 100}% - 30px)`, top: `calc(${((rect[1] + rect[3]) / 2) * 100}% - 11px)` }}>
                        {h.label}
                      </div>
                    )}
                  </div>
                ))
              })}
              {found?.page === p.page && <div className="ad-find" style={pct(turned(found.rect, turn))} />}
              {targetRect && <div data-target className="ad-img-target" style={pct(turned(targetRect, turn))} />}
            </div>
            <Tooltip content="Rotate" className="contents">
              <button
                type="button"
                className="ad-img-rotate"
                onClick={() => setTurns((t) => ({ ...t, [p.page]: (turn + 90) % 360 }))}
                aria-label={count > 1 ? `Rotate page ${p.page}` : 'Rotate image'}
              >
                <RotateCw size={16} />
              </button>
            </Tooltip>
          </figure>
        )
      })}
    </div>
  )
}

/** What OCR read on a page, in reading order; low-confidence words underlined in warn, cited words washed. */
function TextPage({ page, count, marks, target }: { page: OcrPage; count: number; marks: Rect[]; target: Rect | null }) {
  return (
    <section data-page={page.page} className="ad-img-reading" aria-label={count > 1 ? `Page ${page.page} text` : 'Recognised text'}>
      {count > 1 && <h3>Page {page.page}</h3>}
      {page.lines.length ? (
        page.lines.map((line, i) => (
          <p key={i}>
            {line.words.map((w, j) => {
              const hit = inside(w, marks)
              const low = w[1] < LOW
              return (
                <span key={j}>
                  <span
                    data-target={target && inside(w, [target]) ? true : undefined}
                    className={`${hit ? 'ad-img-hit' : ''} ${low ? 'ad-img-low' : ''}`}
                    title={low ? `Low confidence (${Math.round(w[1] * 100)}%)` : undefined}
                  >
                    {w[0]}
                  </span>{' '}
                </span>
              )
            })}
          </p>
        ))
      ) : (
        <p className="ad-img-none">No printed text was found{count > 1 ? ' on this page' : ''}.</p>
      )}
    </section>
  )
}
