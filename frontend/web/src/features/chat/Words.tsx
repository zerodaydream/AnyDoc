import type { ReactNode } from 'react'

/**
 * Text as words that fade in as they appear (index.css `.ad-word`). Each word keeps its key as the text grows, so only
 * new words animate. `tail` (citation pills) is kept on the same line as the last word, so a pill can't wrap away
 * from the sentence it belongs to.
 */
export function Words({ text, tail, animate, stillBefore = 0 }: { text: string; tail?: ReactNode; animate: boolean; stillBefore?: number }) {
  // stillBefore: words starting before this offset were already on screen when this component mounted (the saved
  // message taking over from the live one): they don't fade in again.
  const parts = text.trimEnd().split(/(\s+)/)
  const last = parts.length - 1
  const starts: number[] = []
  parts.reduce((at, p) => (starts.push(at), at + p.length), 0)
  return (
    <>
      {parts.map((p, i) =>
        i % 2 ? (
          p // whitespace between words
        ) : (
          <span key={i} className={`${animate && starts[i] >= stillBefore ? 'ad-word' : ''}${i === last ? ' whitespace-nowrap' : ''}`}>
            {p}
            {i === last && tail}
          </span>
        ),
      )}{' '}
    </>
  )
}
