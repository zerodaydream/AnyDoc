import type { Citation, Segment } from '../../lib/api'
import { joinSegments } from './markdown'

/** An answer as plain text for the clipboard: its verified sentences with [n] markers, then the quoted sources. */
export function answerText(segments: (Segment & { numbered: { n: number; c: Citation }[] })[]): string {
  const kept = segments.filter((s) => !s.retracted && s.text.trim())
  const body = joinSegments(kept.map((s) => s.text.trimEnd() + s.numbered.map(({ n }) => ` [${n}]`).join(''))).source.trim()
  const sources = kept.flatMap((s) => s.numbered)
  if (!sources.length) return body
  const line = ({ n, c }: { n: number; c: Citation }) => {
    const where = c.ref ?? (c.page ? `Page ${c.page}` : '')
    return `[${n}] ${where ? `${where}: ` : ''}“${c.quote.trim()}”`
  }
  return `${body}\n\nSources\n${sources.map(line).join('\n')}`
}
