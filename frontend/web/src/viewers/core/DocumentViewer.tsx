import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Download, ListTree, Maximize2, Minus, Plus, Search, SquareDashedMousePointer, X } from 'lucide-react'
import { Suspense, useEffect, useRef, useState } from 'react'
import type { DocumentOut } from '../../lib/api'
import { Tooltip } from '../../components/ui/Tooltip'
import { useUi } from '../../stores/ui'
import type { ViewerHandle, ViewerState } from './contract'
import { adapters, usesRenditions } from './registry'
import { useViewerSource } from './source'
import { ViewerPreparing } from './ViewerPreparing'
import { SelectionLayer } from './SelectionLayer'
import { AskSelectionButton } from '../../features/selection/AskSelectionButton'
import { useSelection } from '../../features/selection/store'

const btn = 'inline-flex h-8 min-w-8 items-center justify-center rounded-md px-1.5 text-muted hover:bg-surface hover:text-fg disabled:opacity-40'
// Touch screens: a finger drag scrolls, so drawing an area needs its own toggle. A mouse drags an area anyway.
const coarse = () => typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches

/** `ask`: a drag in the document offers "Ask about this" (off on shared, read-only pages). */
export function DocumentViewer({ doc, ask = false }: { doc: DocumentOut; ask?: boolean }) {
  const Adapter = doc.format ? adapters[doc.format] : undefined
  const handle = useRef<ViewerHandle>(null)
  const stage = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<ViewerState>({ status: 'loading' })
  // Fixed at mount (the viewer is keyed by document): did this document open while still being prepared?
  const [wasPreparing] = useState(() => usesRenditions.has(doc.format ?? '') && doc.status !== 'ready')
  const [query, setQuery] = useState('')
  const [pageDraft, setPageDraft] = useState<string | null>(null)
  const [outlineOpen, setOutlineOpen] = useState(false)
  const active = useUi((s) => s.active)
  const [step, setStep] = useState({ seq: -1, idx: 0 })
  const region = step.seq === active?.seq ? step.idx : 0
  const source = useViewerSource(doc.id)
  const drawing = useSelection((s) => s.drawing)
  const setDrawing = useSelection((s) => s.setDrawing)
  const [hasAreas, setHasAreas] = useState(false) // this format's viewer can map a drawn area (pages, slides, images)
  useEffect(() => {
    if (state.status === 'ready') setHasAreas(typeof handle.current?.areaSurface === 'function')
  }, [state.status])
  const canDraw = ask && state.status === 'ready' && hasAreas && coarse()
  const outline = useQuery({
    queryKey: ['outline', source.key],
    queryFn: source.outline,
    enabled: doc.status === 'ready',
    staleTime: Infinity,
  })

  useEffect(() => {
    if (!active || state.status !== 'ready') return
    const { flags, location } = active.citation
    const low = flags.includes('low_confidence')
    handle.current?.highlight([{ location, lowConfidence: low, ai: flags.includes('ai_vision'), label: String(active.n) }])
    handle.current?.navigateTo(active.citation.location, 0)
  }, [active, state.status])

  useEffect(() => {
    if (!outlineOpen) return
    const close = (e: KeyboardEvent | MouseEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !(e.target as HTMLElement).closest('[data-outline]')) setOutlineOpen(false)
    }
    window.addEventListener('keydown', close)
    window.addEventListener('mousedown', close)
    return () => {
      window.removeEventListener('keydown', close)
      window.removeEventListener('mousedown', close)
    }
  }, [outlineOpen])

  const regions = active?.citation.location.regions.length ?? 0
  const stepRegion = (d: number) => {
    if (!active) return
    const next = (region + d + regions) % regions
    setStep({ seq: active.seq, idx: next })
    handle.current?.navigateTo(active.citation.location, next)
  }

  if (!Adapter) return <p className="p-8 text-muted">This file type can’t be displayed yet.</p>
  const preparing = usesRenditions.has(doc.format ?? '') && doc.status !== 'ready'
  // Find and zoom act on a loaded viewer only: off while the document is preparing, loading or failed to show.
  const idle = state.status !== 'ready'

  return (
    <section className="flex h-full min-w-0 flex-col bg-sunken" aria-label="Document viewer">
      <div className="flex h-14 shrink-0 items-center gap-1 border-b border-line bg-bg px-2">
        <div className="relative" data-outline>
          <Tooltip content={outline.data?.length ? 'Sections' : 'No sections in this file'}>
            <button
              className={`${btn} gap-1.5 px-2`}
              onClick={() => setOutlineOpen((o) => !o)}
              disabled={!outline.data?.length}
              aria-expanded={outlineOpen}
              aria-haspopup="menu"
              aria-label="Sections"
            >
              <ListTree size={16} />
              <span className="hidden text-[0.8125rem] lg:inline">Sections</span>
            </button>
          </Tooltip>
          {outlineOpen && (
            <ul role="menu" className="absolute left-0 top-10 z-20 max-h-[60vh] w-72 overflow-y-auto rounded-xl border border-line bg-bg p-1">
              {outline.data?.map((o) => (
                <li key={o.block_id} role="none">
                  <button
                    role="menuitem"
                    onClick={() => {
                      handle.current?.navigateTo(o.location)
                      setOutlineOpen(false)
                    }}
                    className="flex w-full items-baseline gap-3 rounded-lg px-2.5 py-1.5 text-left text-[0.8125rem] text-fg hover:bg-surface"
                  >
                    <span className="min-w-0 flex-1 truncate">{o.text}</span>
                    <span className="shrink-0 tabular-nums text-muted">{o.ref.replace(/^(page|line)s? /, '')}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {state.pages ? (
          <form
            className="flex items-center gap-1 pl-1 text-[0.8125rem] text-muted"
            onSubmit={(e) => {
              e.preventDefault()
              if (pageDraft) handle.current?.goToPage(Number(pageDraft))
              setPageDraft(null)
            }}
          >
            <input
              value={pageDraft ?? String(state.page ?? 1)}
              onChange={(e) => setPageDraft(e.target.value.replace(/\D/g, ''))}
              onBlur={() => setPageDraft(null)}
              inputMode="numeric"
              aria-label="Page number"
              className="h-7 w-10 rounded-md border border-line bg-surface text-center tabular-nums text-fg outline-none focus:border-accent"
            />
            <span className="whitespace-nowrap tabular-nums">of {state.pages}</span>
          </form>
        ) : null}

        {regions > 1 && (
          <div className="ml-2 flex shrink-0 items-center rounded-md border border-line text-[0.8125rem]" aria-label="Evidence locations">
            <Tooltip content="Previous place">
              <button className={btn} onClick={() => stepRegion(-1)} aria-label="Previous evidence location">
                <ChevronLeft size={15} />
              </button>
            </Tooltip>
            <span className="whitespace-nowrap tabular-nums text-fg">
              {region + 1} of {regions}
            </span>
            <Tooltip content="Next place">
              <button className={btn} onClick={() => stepRegion(1)} aria-label="Next evidence location">
                <ChevronRight size={15} />
              </button>
            </Tooltip>
          </div>
        )}

        <div className="ml-auto flex min-w-0 items-center gap-0.5">
          <form
            className={`mr-1 hidden h-8 min-w-0 items-center rounded-lg border border-line bg-surface pl-2 focus-within:border-accent/70 sm:flex ${idle ? 'opacity-40' : ''}`}
            role="search"
            onSubmit={(e) => {
              e.preventDefault()
              if (query) handle.current?.search(query)
            }}
          >
            <Search size={14} className="text-muted" aria-hidden />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && e.shiftKey && query) {
                  e.preventDefault()
                  handle.current?.search(query, true)
                }
              }}
              placeholder="Find"
              aria-label="Find in document"
              disabled={idle}
              className="h-full w-28 min-w-10 shrink bg-transparent px-2 text-[0.8125rem] text-fg outline-none placeholder:text-muted lg:w-40"
            />
            {query && !idle && (
              <>
                <Tooltip content="Previous match (Shift+Enter)">
                  <button type="button" className={btn} onClick={() => handle.current?.search(query, true)} aria-label="Previous match">
                    <ChevronUp size={14} />
                  </button>
                </Tooltip>
                <Tooltip content="Next match (Enter)">
                  <button type="submit" className={btn} aria-label="Next match">
                    <ChevronDown size={14} />
                  </button>
                </Tooltip>
              </>
            )}
          </form>
          <Tooltip content="Zoom out">
            <button className={btn} onClick={() => handle.current?.zoom('out')} disabled={idle} aria-label="Zoom out">
              <Minus size={15} />
            </button>
          </Tooltip>
          <span className="hidden w-11 text-center text-[0.8125rem] tabular-nums text-muted sm:inline">{state.scale ? `${Math.round(state.scale * 100)}%` : ''}</span>
          <Tooltip content="Zoom in">
            <button className={btn} onClick={() => handle.current?.zoom('in')} disabled={idle} aria-label="Zoom in">
              <Plus size={15} />
            </button>
          </Tooltip>
          <Tooltip content="Fit to width">
            <button className={`${btn} max-sm:hidden`} onClick={() => handle.current?.zoom('fit-width')} disabled={idle} aria-label="Fit to width">
              <Maximize2 size={14} />
            </button>
          </Tooltip>
          {canDraw && (
            <Tooltip content="Select an area to ask about">
              <button
                className={`${btn} ${drawing ? 'bg-accent/15 text-accent' : ''}`}
                onClick={() => setDrawing(!drawing)}
                aria-pressed={drawing}
                aria-label="Select an area to ask about"
              >
                <SquareDashedMousePointer size={15} aria-hidden />
              </button>
            </Tooltip>
          )}
          <Tooltip content={`Download`}>
            <a className={btn} href={`${doc.file_url}?download=1`} download={doc.filename} aria-label={`Download ${doc.filename}`}>
              <Download size={15} aria-hidden />
            </a>
          </Tooltip>
          {state.modes && (
            <div role="radiogroup" aria-label="View" className="ml-2 flex h-8 shrink-0 items-center gap-0.5 rounded-lg p-0.5 text-[0.8125rem]">
              {state.modes.map((m) => (
                <button
                  key={m.id}
                  role="radio"
                  aria-checked={state.mode === m.id}
                  onClick={() => handle.current?.setMode?.(m.id)}
                  className={`h-7 rounded-md px-2.5 transition-colors ${
                    state.mode === m.id ? 'bg-surface font-medium text-fg' : 'text-muted hover:text-fg'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
      <div ref={stage} className="relative min-h-0 flex-1">
        {state.status === 'error' && (
          <p role="alert" className="absolute inset-x-0 top-8 z-10 mx-auto max-w-md text-center text-danger">
            {state.message}
          </p>
        )}
        {preparing ? (
          <ViewerPreparing doc={doc} />
        ) : (
          <>
            <Suspense fallback={null}>
              <Adapter src={doc.file_url} renditions={doc.renditions_url} format={doc.format ?? ''} ref={handle} onState={setState} />
            </Suspense>
            {/* Until the viewer has something to show (e.g. the first page image), keep the sheet on screen instead of
                a blank page. Straight after preparing it stays put; otherwise it appears only for slow loads. */}
            {state.status === 'loading' && <ViewerPreparing doc={doc} opening delayed={!wasPreparing} />}
            {ask && state.status === 'ready' && (
              <>
                <SelectionLayer root={stage} handle={handle} />
                <AskSelectionButton />
                {drawing && (
                  <div className="absolute inset-x-0 top-3 z-30 flex justify-center px-3">
                    <div role="status" className="flex items-center gap-2 rounded-full border border-line bg-bg py-1 pl-3 pr-1 text-[0.8125rem] text-fg shadow-lg">
                      Drag over the page to select an area
                      <button
                        type="button"
                        onClick={() => setDrawing(false)}
                        aria-label="Stop selecting an area"
                        className="grid size-7 place-items-center rounded-full text-muted hover:bg-surface hover:text-fg"
                      >
                        <X size={14} aria-hidden />
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </>
        )}
      </div>
    </section>
  )
}
