import type { ReactNode } from 'react'

/**
 * Text as words that fade in as they appear (index.css `.ad-word`). Each word keeps its key as the text grows, so only
 * new words animate. `tail` (citation pills) is kept on the same line as the last word, so a pill can't wrap away
 * from the sentence it belongs to. Whitespace is kept as given.
 */
const isUrl = (word: string) => /^https?:\/\//i.test(word)

/** A web address with break points after each path slash (as in print), so a long one wraps along its path instead
 * of jumping whole to the next line. Its last segment stays on one line with `tail` (the citation pills). */
function breakableUrl(word: string, tail: ReactNode): ReactNode {
  const cut = word.indexOf('//') + 2
  const bits = word.slice(cut).split(/(?<=\/)/).filter(Boolean)
  bits[0] = word.slice(0, cut) + (bits[0] ?? '') // never break right after "https://"
  const end = bits.pop()
  return (
    <>
      {bits.map((b, i) => (
        <span key={i}>
          {b}
          <wbr />
        </span>
      ))}
      <span className={tail ? 'whitespace-nowrap' : undefined}>
        {end}
        {tail}
      </span>
    </>
  )
}

export function Words({
  text,
  tail,
  animate,
  stillBefore = 0,
  refade = false,
}: {
  text: string
  tail?: ReactNode
  animate: boolean
  stillBefore?: number
  refade?: boolean // a word that changes in place fades in again (live dictation revises its draft)
}) {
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
          <span key={refade ? `${i}:${p}` : i} className={`${animate && starts[i] >= stillBefore ? 'ad-word' : ''}${i === last && tail && !isUrl(p) ? ' whitespace-nowrap' : ''}`}>
            {isUrl(p) ? breakableUrl(p, i === last && tail) : p}
            {i === last && !isUrl(p) && tail}
          </span>
        ) : null,
      )}
    </>
  )
}
