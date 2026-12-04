import { authFetch } from './auth'
// Types mirror backend/api/*.py. Locations come from the backend IR only.

export type Rect = [number, number, number, number] // PDF user space, origin bottom-left (PPTX: slide points, top-left)
export type PdfLocation = {
  kind: 'pdf'
  regions: { page: number; rects: Rect[] }[]
  char_start?: number | null
  char_end?: number | null
}
/** Code-point offsets into the decoded, newline-normalised text; lines 1-based inclusive. */
export type TextRegion = { char_start: number; char_end: number; line_start: number; line_end: number }
export type TextLocation = { kind: 'text'; regions: TextRegion[] }
/** `para`: n-th rendered paragraph (document order, incl. table cells); offsets are code points into its text. */
export type DocxRegion = { para: number; char_start: number; char_end: number }
export type DocxLocation = {
  kind: 'docx'
  regions: DocxRegion[]
  paragraph_start?: number | null
  paragraph_end?: number | null
  table?: number | null
  row_start?: number | null
  row_end?: number | null
}
/** A rectangle of cells: rows as the file numbers them from 1 (CSV records, spreadsheet rows), columns from 0. */
export type CellRegion = { row_start: number; row_end: number; col_start: number; col_end: number }
export type CsvRegion = CellRegion
export type CsvLocation = {
  kind: 'csv'
  regions: CellRegion[]
  rows: number // distinct rows covered
  columns?: string[] // names of the columns covered; empty = whole rows
  truncated?: boolean
}
/** Cells of one worksheet; `sheet` is its position among the workbook's worksheets (hidden ones included). */
export type XlsxLocation = {
  kind: 'xlsx'
  sheet: number
  sheet_name: string
  regions: CellRegion[]
  rows: number
  columns?: string[]
  truncated?: boolean
}
/** A JSON value or a run of array elements: code-point span + lines, as in TextRegion. `path` is a JSONPath for
 * people; `keys`: only these members of each element in the run (empty = whole values). */
export type JsonRegion = TextRegion & { path: string; keys?: string[] }
export type JsonLocation = { kind: 'json'; regions: JsonRegion[]; nodes: number; truncated?: boolean }
/** An XML element, attribute or text, or a run of same-name elements: code-point span + lines. `path` is an XPath for
 * people; `keys`: only these children / attributes ("@id") of each element in the run. */
export type XmlRegion = TextRegion & { path: string; keys?: string[] }
export type XmlLocation = { kind: 'xml'; regions: XmlRegion[]; nodes: number; truncated?: boolean }
/** A slide's shape, or text in its notes / a comment, or cells of a slide table or chart. Rects and `box` are slide
 * points, origin top-left, y down; `rects` empty = highlight the shape's `box`. */
export type PptxRegion = {
  slide: number // 1-based, hidden slides included
  part: 'slide' | 'notes' | 'comment' | 'chart'
  shape?: number | null
  shape_name?: string
  box?: Rect | null
  rects: Rect[]
  char_start?: number | null
  char_end?: number | null
  cells?: CellRegion[]
  comment?: number | null
}
export type PptxLocation = { kind: 'pptx'; regions: PptxRegion[] }
/** Rects are normalised [x0, y0, x1, y1] (0..1, origin top-left) of the page image the viewer shows. */
export type ImageRegion = { page: number; rects: Rect[] }
export type ImageLocation = { kind: 'image'; regions: ImageRegion[]; char_start?: number | null; char_end?: number | null }
/** Milliseconds from the start of the recording; words index the transcript rendition (end exclusive). */
export type AudioRegion = { start_ms: number; end_ms: number; word_start: number; word_end: number }
export type AudioLocation = {
  kind: 'audio'
  regions: AudioRegion[]
  speaker?: string | null
  char_start?: number | null
  char_end?: number | null
}
/** A video scene: on screen from start_ms to end_ms; index is 1-based in frames.json; rects normalised to the picture. */
export type VideoFrame = { index: number; start_ms: number; end_ms: number; rects: Rect[] }
/** Speech cites `regions` (as audio, over transcript.json); on-screen text cites `frames`. */
export type VideoLocation = {
  kind: 'video'
  regions: AudioRegion[]
  frames: VideoFrame[]
  speaker?: string | null
  char_start?: number | null
  char_end?: number | null
}
export type SourceLocation =
  | PdfLocation
  | TextLocation
  | DocxLocation
  | CsvLocation
  | XlsxLocation
  | JsonLocation
  | XmlLocation
  | PptxLocation
  | ImageLocation
  | AudioLocation
  | VideoLocation

/** Where a citation is, in words: the backend's `ref` ("lines 12–14"); older messages only have a page. */
export function whereLabel(c: { ref?: string | null; page?: number | null }, capital = false): string {
  const s = c.ref ?? (c.page != null ? `page ${c.page}` : '')
  return capital ? s.charAt(0).toUpperCase() + s.slice(1) : s
}

export type Citation = {
  block_id: string
  quote: string
  page: number | null
  ref?: string // absent on messages stored before TXT/MD support
  location: SourceLocation
  match: 'exact' | 'normalized' | 'fuzzy'
  score: number
  flags: string[]
}

export type DocStatus =
  | 'pending' | 'uploading' | 'uploaded' | 'validating' | 'queued'
  | 'processing' | 'indexing' | 'ready' | 'failed' | 'cancelled'

export type DocumentOut = {
  id: string
  title: string
  filename: string
  format: string | null
  size_bytes: number
  page_count: number | null
  extent: string | null // "15 pages", "1,240 lines"
  version: number
  status: DocStatus
  progress: number
  stage_detail: string | null
  error: { code: string; message: string } | null
  file_url: string
  renditions_url?: string | null // files the viewer reads instead of the original (a workbook's sheets)
  created_at: string // when it was added
  ingested_at: string | null // when it became ready to ask
  correctable: boolean // the owner can correct its extracted text (an audio transcript)
  corrected_at: string | null // last correction: answers given before it read the older text
  deletes_at?: string | null // idle Free document: when it will be deleted unless opened (within the warning window)
}

/** The owner's corrections over extracted words ([start, end) word indices of the extraction) and speaker names. */
export type CorrectionEdit = { start: number; end: number; text: string }
export type Corrections = { revision: number; edits: CorrectionEdit[]; speakers: Record<string, string>; updated_at: string | null }
export type CorrectionsChange = {
  revision: number
  edits?: CorrectionEdit[]
  revert?: number[]
  revert_all?: boolean
  speakers?: Record<string, string | null>
}

export type Segment = { text: string; citations: Citation[]; retracted?: string }
export type AnswerStatus = 'answered' | 'partial' | 'insufficient_evidence' | 'conflicting_evidence' | 'error' | 'stopped'
export type Closest = { block_id: string; page: number | null; ref?: string; quote: string; location: SourceLocation }

export type WebResult = {
  status: 'answered' | 'not_found' | 'unavailable'
  query: string
  segments: { text: string; sources: number[] }[]
  sources: { title: string; uri: string; domain: string }[]
  engine?: string // the search engine that ran the query
  note: string | null
}

export type MessageOut = {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: string
  segments: Segment[]
  reasoning: string | null
  suggestion?: string | null // older answers only; newer ones carry follow-ups
  followups?: string[] | null
  web?: WebResult | null
  model: string | null
  thinking_level: string | null
  thinking_ms: number | null
  error?: string | null
  feedback?: Feedback | null
  rewrite?: { style: RewriteStyle } | null // a question asked again: more detail, shorter or simpler
  selection?: { label: string; text: string; area: boolean } | null // a question about a selection in the viewer
  created_at: string
}

/** A public link the owner made: one answer ("message") or the whole conversation ("thread"). */
/** "sources": the chat and cited passages only. "document" (Pro): also the whole file, viewer and download. */
export type ShareAccess = 'sources' | 'document'
export type Theme = 'dark' | 'light'
export type ShareOut = { id: string; token: string; kind: 'message' | 'thread'; access: ShareAccess; theme: Theme; title: string; created_at: string; expires_at: string }
/** A cited quote as a share viewer gets it: the passage around the quote, never the document. */
export type SharedCitation = Citation & { passage: { before: string; quote: string; after: string } | null }
export type SharedMessage =
  | { id: string; role: 'user'; content: string; rewrite?: { style: RewriteStyle } | null }
  | { id: string; role: 'assistant'; status: string; segments: (Segment & { citations: SharedCitation[] })[]; web?: WebResult | null }
export type PublicShare = {
  kind: 'message' | 'thread'
  access: ShareAccess // what this visit gets (a document link whose owner left Pro shows sources only)
  document: DocumentOut | null // with public file URLs, on document links
  theme: Theme // the sharer's theme when the link was made
  title: string
  document_title: string
  document_format: string | null
  created_at: string
  expires_at: string
  messages: SharedMessage[]
}
/** The public address of a share link. It carries the sharer's theme so the page opens in it before anything loads,
 * for every viewer. */
export const shareUrl = (link: { token: string; theme: Theme }) => `${location.origin}/s/${link.token}?theme=${link.theme}`

export type RewriteStyle = 'detail' | 'shorter' | 'simpler'
export type FeedbackReason = 'not_in_document' | 'wrong_source' | 'incomplete' | 'unclear' | 'other'
/** The reader's rating of an answer; reasons and note only ever come with a thumbs down. */
export type Feedback = { rating: 'up' | 'down'; reasons: FeedbackReason[]; note: string }

export type ModelInfo = {
  id: string
  provider: string // the picker tab: gemini | groq
  name: string
  input_token_limit: number | null
  output_token_limit: number | null
  thinking: boolean
  available: boolean
  thinking_levels: string[] // levels this model accepts ([] when it doesn't think)
  default_thinking: string | null
}

export type ModelsOut = {
  models: ModelInfo[]
  default_model: string
  thinking_levels: string[]
  default_thinking: string
  max_question_chars: number
}

export type SessionOut = {
  id: string
  title: string | null
  document_id: string
  document_title: string
  document_filename: string // uploaded name with its extension
  document_status: DocStatus
  document_format: string | null
  created_at: string
  updated_at: string
}

export type OutlineItem = { block_id: string; text: string; page: number | null; ref: string; location: SourceLocation }
export type FormatInfo = { name: string; label: string; extensions: string[]; max_mb: number }
/** GET /api/help: the help page for the formats this server accepts now (text from backend/help.json). */
export type FormatHelp = FormatInfo & { title: string; limit: string; summary: string; how: string[]; ask: string[]; notes: string[] }
export type HelpOut = { title: string; intro: string; notes: string[]; formats: FormatHelp[] }

export class ApiError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new ApiError(body?.error?.code ?? `http_${res.status}`, body?.error?.message ?? `Request failed (${res.status}).`)
  }
  return res.json() as Promise<T>
}

const JSON_HEADERS = { 'Content-Type': 'application/json' }

export const api = {
  listDocuments: () => authFetch('/api/documents').then(json<DocumentOut[]>),
  getDocument: (id: string) => authFetch(`/api/documents/${id}`).then(json<DocumentOut>),
  models: () => authFetch('/api/models').then(json<ModelsOut>),
  formats: () => authFetch('/api/formats').then(json<FormatInfo[]>),
  help: () => authFetch('/api/help').then(json<HelpOut>),
  outline: (id: string) => authFetch(`/api/documents/${id}/outline`).then(json<OutlineItem[]>),
  sessions: () => authFetch('/api/sessions').then(json<SessionOut[]>),
  createSession: (documentId: string) =>
    authFetch('/api/sessions', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ document_id: documentId }) }).then(
      json<SessionOut>,
    ),
  renameSession: (id: string, title: string) =>
    authFetch(`/api/sessions/${id}`, { method: 'PATCH', headers: JSON_HEADERS, body: JSON.stringify({ title }) }).then(json<SessionOut>),
  /** Hard delete. `document_deleted`: it was the document's last conversation, so the document was erased too. */
  deleteSession: async (id: string): Promise<{ document_deleted: boolean }> => {
    const res = await authFetch(`/api/sessions/${id}`, { method: 'DELETE' })
    if (res.status === 404) return { document_deleted: false }
    if (res.status === 409) throw new ApiError('still_processing', 'Its document is still being processed. Try again when it’s ready.')
    if (!res.ok) throw new ApiError(`http_${res.status}`, 'Could not delete the conversation.')
    return res.json() as Promise<{ document_deleted: boolean }>
  },
  messages: (sessionId: string) => authFetch(`/api/sessions/${sessionId}/messages`).then(json<MessageOut[]>),
  /** Shares an answer (with its question) or, without `messageId`, the whole conversation. Same target = same link. */
  createShare: (sessionId: string, messageId?: string, access: ShareAccess = 'sources') =>
    authFetch('/api/shares', {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({
        session_id: sessionId,
        message_id: messageId ?? null,
        access,
        theme: document.documentElement.dataset.theme === 'light' ? 'light' : 'dark', // the page opens in this theme
      }),
    }).then(
      json<ShareOut>,
    ),
  shares: () => authFetch('/api/shares').then(json<ShareOut[]>),
  deleteShare: (id: string) => authFetch(`/api/shares/${id}`, { method: 'DELETE' }).then(json<{ deleted: number }>),
  deleteAllShares: () => authFetch('/api/shares', { method: 'DELETE' }).then(json<{ deleted: number }>),
  /** No sign-in: anyone with the token reads the snapshot. */
  publicShare: (token: string) => fetch(`/api/public/shares/${encodeURIComponent(token)}`).then(json<PublicShare>),
  /** Sends a message from the profile page: product feedback or a support request. */
  sendFeedback: (kind: 'feedback' | 'support', text: string) =>
    authFetch('/api/feedback', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ kind, text }) }).then(json<{ ok: true }>),
  /** Sets the profile picture (already shrunk in the browser); returns its new version. */
  setAvatar: (picture: Blob) => authFetch('/api/profile/avatar', { method: 'PUT', body: picture }).then(json<{ version: string }>),
  removeAvatar: () => authFetch('/api/profile/avatar', { method: 'DELETE' }).then((r) => { if (!r.ok) throw new Error('remove') }),
  /** Saves a thumbs up/down on an answer; `{ rating: null }` clears it. */
  rateAnswer: (sessionId: string, messageId: string, f: Feedback | { rating: null }) =>
    authFetch(`/api/sessions/${sessionId}/messages/${messageId}/feedback`, { method: 'PUT', headers: JSON_HEADERS, body: JSON.stringify(f) }).then(
      json<Feedback | { rating: null }>,
    ),
  upload: (file: File) =>
    authFetch(`/api/documents?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }).then(json<DocumentOut>),
  cancel: (id: string) => authFetch(`/api/documents/${id}/cancel`, { method: 'POST' }).then(json<DocumentOut>),
  retry: (id: string) => authFetch(`/api/documents/${id}/retry`, { method: 'POST' }).then(json<DocumentOut>),
  corrections: (id: string) => authFetch(`/api/documents/${id}/corrections`).then(json<Corrections>),
  correct: (id: string, change: CorrectionsChange) =>
    authFetch(`/api/documents/${id}/corrections`, { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(change) }).then(
      json<Corrections>,
    ),
}

export const TERMINAL: DocStatus[] = ['ready', 'failed', 'cancelled']
