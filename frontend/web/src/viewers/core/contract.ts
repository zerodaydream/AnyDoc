import type { ComponentType, Ref } from 'react'
import type { Rect, SourceLocation } from '../../lib/api'

// ai: an AI vision reading (a picture described, handwriting or a signature read), not the document's own text.
export type Highlight = { location: SourceLocation; lowConfidence?: boolean; ai?: boolean; label?: string }

/** Imperative handle every viewer adapter implements. Chat/citation code depends only on this. */
export type ViewerHandle = {
  navigateTo(location: SourceLocation, regionIndex?: number): void
  highlight(highlights: Highlight[]): void
  clearHighlights(): void
  search(query: string, previous?: boolean): void
  zoom(action: 'in' | 'out' | 'fit-width' | 'fit-page'): void
  goToPage(page: number): void // no-op for formats without pages (they never report `pages`)
  setMode?(mode: string): void // for viewers that report `modes`
  /** Page-like surface a drag starting on `target` draws an area over (a PDF page, slide, image, video frame); null
   * lets the drag select text as usual. Viewers without pictures leave this out. */
  areaSurface?(target: Element): HTMLElement | null
  /** An area drawn on `surface` (`box` normalised to its box, origin top-left) in the format's own location, with
   * the picture to read it from. */
  captureArea?(surface: HTMLElement, box: Rect): AreaCapture | null
  /** Where a text selection starting at `node` is, in words ("page 3"); empty when the format has no such unit. */
  selectionLabel?(node: Node): string
}

/** A drawn area mapped by its viewer: the location citations of it use, and what to crop its picture from. */
export type AreaCapture = {
  location: SourceLocation
  label: string // "page 3", "slide 2", "0:42"
  source?: HTMLCanvasElement | HTMLImageElement | HTMLVideoElement
  crop?: Rect // normalised to the source's own pixels
  turn?: number // degrees clockwise the source is shown turned (image pages)
}

/** Display modes a viewer offers (e.g. Markdown "Preview" / "Markdown"); the toolbar shows them as a toggle. */
export type ViewerMode = { id: string; label: string }

export type ViewerState = {
  status: 'loading' | 'ready' | 'error'
  message?: string
  page?: number
  pages?: number
  scale?: number
  modes?: ViewerMode[]
  mode?: string
}

export type ViewerProps = {
  src: string
  renditions?: string | null // base URL of derived view files, for formats whose viewer doesn't parse the original
  format: string // the backend's validated format; one adapter may serve several (text + markdown)
  ref: Ref<ViewerHandle>
  onState: (s: ViewerState) => void
}

export type ViewerAdapter = ComponentType<ViewerProps>
