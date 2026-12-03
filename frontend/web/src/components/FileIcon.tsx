/**
 * File-type icon (EveryDoc's own artwork, owner-approved 2026-11-30): a page with a folded corner, a sketch of the
 * format's content, and the extension on the format's colour. Page colours follow the theme (--icon-page/--icon-line).
 */

type Glyph = 'lines' | 'heading' | 'grid' | 'braces' | 'tag' | 'slide' | 'picture' | 'wave' | 'play'
type Style = { label: string; color: string; glyph: Glyph }

// Keyed by the backend's validated format; badge colours sit beside the clay accent in both themes.
const STYLES: Record<string, Style> = {
  pdf: { label: 'PDF', color: '#C8473B', glyph: 'lines' },
  text: { label: 'TXT', color: '#6F6D66', glyph: 'lines' },
  markdown: { label: 'MD', color: '#4E6A85', glyph: 'heading' },
  docx: { label: 'DOC', color: '#2F6BC4', glyph: 'lines' },
  csv: { label: 'CSV', color: '#2E8452', glyph: 'grid' },
  xlsx: { label: 'XLS', color: '#1E7346', glyph: 'grid' },
  json: { label: 'JSON', color: '#A8650F', glyph: 'braces' },
  jsonl: { label: 'JSONL', color: '#A8650F', glyph: 'braces' },
  xml: { label: 'XML', color: '#7A4FB5', glyph: 'tag' },
  pptx: { label: 'PPT', color: '#CC5A22', glyph: 'slide' },
  image: { label: 'IMG', color: '#1D7F86', glyph: 'picture' },
  audio: { label: 'AUD', color: '#B0436E', glyph: 'wave' },
  video: { label: 'VID', color: '#5A55B5', glyph: 'play' },
}
// Images, recordings and videos show their own kind on the badge (JPG, PNG, HEIC, MP3, MP4...).
const IMAGE_LABELS: Record<string, string> = {
  png: 'PNG', jpg: 'JPG', jpeg: 'JPG', webp: 'WEBP', tif: 'TIFF', tiff: 'TIFF', gif: 'GIF', bmp: 'BMP', heic: 'HEIC', heif: 'HEIF',
}
const AUDIO_LABELS: Record<string, string> = { mp3: 'MP3', wav: 'WAV', m4a: 'M4A', flac: 'FLAC', ogg: 'OGG', opus: 'OPUS', webm: 'WEBM' }
const VIDEO_LABELS: Record<string, string> = { mp4: 'MP4', mov: 'MOV', m4v: 'M4V', mkv: 'MKV', webm: 'WEBM' }

const EXTENSIONS: Record<string, string> = {
  pdf: 'pdf', txt: 'text', md: 'markdown', markdown: 'markdown', docx: 'docx', csv: 'csv', tsv: 'csv', xlsx: 'xlsx',
  json: 'json', jsonc: 'json', jsonl: 'jsonl', ndjson: 'jsonl', xml: 'xml', pptx: 'pptx',
  ...Object.fromEntries(Object.keys(IMAGE_LABELS).map((e) => [e, 'image'])),
  ...Object.fromEntries(Object.keys(VIDEO_LABELS).map((e) => [e, 'video'])),
  ...Object.fromEntries(Object.keys(AUDIO_LABELS).map((e) => [e, 'audio'])), // an unvalidated .webm: audio
}

/** The icon style for a validated format, else a file name's extension, else a plain "FILE". */
function fileStyle(format?: string | null, filename?: string | null): Style {
  const ext = filename?.split('.').pop()?.toLowerCase() ?? ''
  const style = STYLES[format ?? ''] ?? STYLES[EXTENSIONS[ext] ?? '']
  if (style?.glyph === 'picture' && IMAGE_LABELS[ext]) return { ...style, label: IMAGE_LABELS[ext] }
  if (style?.glyph === 'wave' && AUDIO_LABELS[ext]) return { ...style, label: AUDIO_LABELS[ext] }
  if (style?.glyph === 'play' && VIDEO_LABELS[ext]) return { ...style, label: VIDEO_LABELS[ext] }
  if (style) return style
  return { label: ext && ext.length <= 4 ? ext.toUpperCase() : 'FILE', color: '#6F6D66', glyph: 'lines' }
}

// Theme colours through `style`: var() isn't reliable in SVG presentation attributes.
const STROKE = { style: { stroke: 'var(--icon-line)' }, strokeWidth: 1.75, strokeLinecap: 'round' as const, fill: 'none' }

function Content({ glyph }: { glyph: Glyph }) {
  switch (glyph) {
    case 'heading':
      return <path d="M9 13.5h7M9 18.5h14" {...STROKE} strokeWidth={2.25} />
    case 'grid':
      return <path d="M9 12.5h14v7.5H9zM9 16.25h14M14 12.5V20" {...STROKE} strokeWidth={1.4} strokeLinejoin="round" />
    case 'braces':
      return <path d="M12.5 11.5c-1.5 0-2 .7-2 1.9v1.4c0 .7-.4 1-1.3 1.1.9.1 1.3.4 1.3 1.1v1.4c0 1.2.5 1.9 2 1.9M19.5 11.5c1.5 0 2 .7 2 1.9v1.4c0 .7.4 1 1.3 1.1-.9.1-1.3.4-1.3 1.1v1.4c0 1.2-.5 1.9-2 1.9" {...STROKE} strokeWidth={1.5} />
    case 'tag':
      return <path d="M13 12.5 9.5 16l3.5 3.5M19 12.5l3.5 3.5-3.5 3.5M17 11.5l-2 9" {...STROKE} strokeWidth={1.5} strokeLinejoin="round" />
    case 'picture':
      return <path d="M9 12h14v8.5H9zM9.5 20l4.5-4.5 3 3 2-2 3.5 3.5M19.6 14.6h.01" {...STROKE} strokeWidth={1.4} strokeLinejoin="round" />
    case 'wave':
      return <path d="M9 16.25v.01M12 14v4.5M15 11.5v9.5M18 13.25v6M21 15v2.5M23.5 16.25v.01" {...STROKE} strokeWidth={1.75} />
    case 'play':
      return <path d="M9 12h14v8.5H9zM14.75 14.1v4.3l3.6-2.15z" {...STROKE} strokeWidth={1.4} strokeLinejoin="round" />
    case 'slide':
      return <path d="M9 12h14v8.5H9zM12.5 15h7M12.5 17.5h4.5" {...STROKE} strokeWidth={1.4} strokeLinejoin="round" />
    default:
      return <path d="M9 14.5h11M9 18.5h14" {...STROKE} />
  }
}

export function FileIcon({
  format,
  filename,
  size = 24,
  label,
  className,
}: {
  format?: string | null
  filename?: string | null
  size?: number // height in px; the page is 4:5
  label?: string // accessible name; omitted = decorative (the file name is already written beside it)
  className?: string
}) {
  const s = fileStyle(format, filename)
  const font = s.label.length <= 3 ? 8 : s.label.length === 4 ? 6.6 : 5.6
  return (
    <svg
      viewBox="0 0 32 40"
      width={size * 0.8}
      height={size}
      className={`shrink-0 ${className ?? ''}`}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <path
        d="M7 1.75h12.6c.46 0 .9.18 1.24.51l7.9 7.9c.33.33.51.78.51 1.24V35a3.25 3.25 0 0 1-3.25 3.25H7A3.25 3.25 0 0 1 3.75 35V5A3.25 3.25 0 0 1 7 1.75Z"
        style={{ fill: 'var(--icon-page)', stroke: 'var(--icon-line)' }}
        strokeWidth={1.5}
      />
      <path d="M19.75 2v5.75A3.25 3.25 0 0 0 23 11h5.75" fill="none" style={{ stroke: 'var(--icon-line)' }} strokeWidth={1.5} />
      <Content glyph={s.glyph} />
      <rect x="6" y="23.5" width="20.5" height="11" rx="2.5" fill={s.color} />
      <text
        x="16.25"
        y={29 + font * 0.33}
        textAnchor="middle"
        style={{ fontFamily: 'var(--font-sans)' }}
        fontSize={font}
        fontWeight={800}
        letterSpacing=".15"
        fill="#fff"
      >
        {s.label}
      </text>
    </svg>
  )
}
