import type { ReactNode } from 'react'

/**
 * Text as words that fade in as they appear (index.css `.ad-word`). Each word keeps its key as the text grows, so only
 * new words animate. `tail` (citation pills) is kept on the same line as the last word, so a pill can't wrap away
 * from the sentence it belongs to. Whitespace is kept as given.
 */
export function Words({ text, tail, animate, stillBefore = 0 }: { text: string; tail?: ReactNode; animate: boolean; stillBefore?: number }) {
  // stillBefore: words starting before this offset were already on screen when the message mounted (the saved
  // message taking over from the live one): they don't fade in again.
  const parts = text.split(/(\s+)/)
  let last = parts.length - 1
  while (last > 0 && !parts[last]) last -= 2 // the last real word (split leaves '' after trailing whitespace)
  const starts: number[] = []
  parts.reduce((at, p) => (starts.push(at), at + p.length), 0)
  return (
    <>
      {parts.map((p, i) =>
        i % 2 ? (
          p // whitespace between words
        ) : p || (i === last && tail) ? (
          <span key={i} className={`${animate && starts[i] >= stillBefore ? 'ad-word' : ''}${i === last && tail ? ' whitespace-nowrap' : ''}`}>
            {p}
            {i === last && tail}
          </span>
        ) : null,
      )}
    </>
  )
}
