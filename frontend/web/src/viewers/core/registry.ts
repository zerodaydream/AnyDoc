import { lazy } from 'react'
import type { ViewerAdapter } from './contract'

const TextViewer = lazy(() => import('../text/TextViewer'))
const JsonViewer = lazy(() => import('../json/JsonViewer'))

// Formats whose viewer reads files made during processing (renditions): they show a preparing state until ready.
export const usesRenditions = new Set(['xlsx', 'pptx', 'image', 'audio', 'video'])

// Keyed by the backend's validated `format`, never the file extension. New format = one line here.
export const adapters: Partial<Record<string, ViewerAdapter>> = {
  pdf: lazy(() => import('../pdf/PdfViewer')),
  text: TextViewer,
  markdown: TextViewer,
  docx: lazy(() => import('../docx/DocxViewer')),
  csv: lazy(() => import('../csv/CsvViewer')),
  xlsx: lazy(() => import('../xlsx/XlsxViewer')),
  json: JsonViewer,
  jsonl: JsonViewer,
  xml: lazy(() => import('../xml/XmlViewer')),
  pptx: lazy(() => import('../pptx/PptxViewer')),
  image: lazy(() => import('../image/ImageViewer')),
  audio: lazy(() => import('../audio/AudioViewer')),
  video: lazy(() => import('../video/VideoViewer')),
}
