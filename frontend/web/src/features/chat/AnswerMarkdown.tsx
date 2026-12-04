import { useEffect, type ReactNode } from 'react'
import type { Citation } from '../../lib/api'
import { CitationMark } from '../citations/Citations'
import { joinSegments, parse, stableCut, type Block, type ListItem, type Run } from './markdown'
import { hasMath, loadKatex } from './katexRender'
import { TeX } from './TeX'
import { Words } from './Words'

/** Renders an answer's segments as Markdown, with each segment's citation pills after its text (or its table row). */

type Numbered = { n: number; c: Citation }
export type ShownSegment = { text: string; retracted?: string; numbered: Numbered[] }
type Piece = Run & { seg: number }

type Props = {
  id: string
  segs: ShownSegment[]
  partial: boolean // text is still arriving
  animate: boolean
  stillBefore: number // source offset already on screen when the message mounted
}

const wordsOf = (s: string) => new Set(s.toLowerCase().match(/[\p{L}\p{N}]{3,}/gu) ?? [])

/** The body row a citation's quote belongs to: the one sharing the most words with it (at least two). */
function bestRow(quote: string, rows: { text: string; last: Piece }[]): Piece | null {
  const q = wordsOf(quote)
  let best: Piece | null = null
  let top = Math.min(2, q.size) - 1
  for (const r of rows) {
    let n = 0
    for (const w of wordsOf(r.text)) if (q.has(w)) n++
    if (n > top) [top, best] = [n, r.last]
  }
  return best
}

export function AnswerMarkdown({ id, segs, partial, animate, stillBefore }: Props) {
  const { source, starts } = joinSegments(segs.map((s) => s.text))
  const blocks = parse(partial ? stableCut(source) : source, partial)
  const math = hasMath(source)
  useEffect(() => {
    if (math) void loadKatex() // fetched while the equation is still streaming, so it never shows as source
  }, [math])

  // Split runs where segments meet, so each piece belongs to one segment.
  const segOf = (at: number) => {
    let i = 0
    while (i + 1 < starts.length && starts[i + 1] <= at) i++
    return i
  }
  const all: Piece[] = []
  const rows: { seg: number; text: string; last: Piece }[] = []
  const split = (runs: Run[]): Piece[] => {
    const out: Piece[] = []
    for (const r of runs) {
      if (r.math) {
        out.push({ ...r, seg: segOf(r.start) }) // an equation is never cut where segments meet
        continue
      }
      let from = 0
      while (from < r.text.length) {
        const seg = segOf(r.start + from)
        const next = starts.find((s, k) => k > seg && s > r.start + from)
        const to = next === undefined ? r.text.length : Math.min(r.text.length, next - r.start)
        out.push({ ...r, text: r.text.slice(from, to), start: r.start + from, seg })
        from = to
      }
    }
    all.push(...out)
    return out
  }
  const pieced = blocks.map((b) => {
    switch (b.type) {
      case 'table': {
        const head = b.head.map(split)
        const body = b.rows.map((row) => {
          const cellsP = row.map(split)
          const flat = cellsP.flat().filter((p) => p.text.trim())
          if (flat.length) rows.push({ seg: flat[flat.length - 1].seg, text: flat.map((p) => p.text).join(' '), last: flat[flat.length - 1] })
          return cellsP
        })
        return { ...b, head, rows: body }
      }
      case 'list':
        return { ...b, items: b.items.map((it) => ({ ...it, runs: split(it.runs) })) }
      case 'hr':
        return b
      case 'math':
        return { ...b, runs: split(b.runs) }
      default:
        return { ...b, runs: split(b.runs) }
    }
  })

  // Pills: after the segment's last words, or on the table row each citation's quote came from.
  const tails = new Map<Piece, Numbered[]>()
  const add = (p: Piece, x: Numbered) => tails.set(p, [...(tails.get(p) ?? []), x])
  segs.forEach((s, i) => {
    if (s.retracted || !s.numbered.length) return
    const mine = all.filter((p) => p.seg === i && p.text.trim())
    if (!mine.length) return
    const segRows = rows.filter((r) => r.seg === i)
    for (const x of s.numbered) add((segRows.length && bestRow(x.c.quote, segRows)) || mine[mine.length - 1], x)
  })

  const text = (p: Piece) => {
    const pills = tails.get(p)?.map(({ n, c }) => <CitationMark key={n} id={id} n={n} citation={c} />)
    const seg = segs[p.seg]
    if (seg?.retracted) {
      return (
        <span key={p.start} className="text-muted line-through decoration-muted/60" title="Removed: couldn’t be verified against the document">
          {p.text}
        </span>
      )
    }
    if (p.math) {
      return (
        <span key={p.start}>
          {p.math === 'display' ? <TeX tex={p.text} display after={pills} open={p.open} punct={p.punct} /> : <TeX tex={p.text} display={false} open={p.open} />}
          {p.math !== 'display' && pills}
        </span>
      )
    }
    // Pills (buttons) never go inside a link or code: interactive content can't nest in <a>, and a pill click must
    // not follow the link. There they follow the element instead.
    const outside = p.code || p.href
    let node: ReactNode = <Words text={p.text} animate={animate} stillBefore={stillBefore - p.start} tail={outside ? undefined : pills} />
    if (p.code) node = <code className="rounded bg-fg/[0.07] px-1 py-px font-mono text-[0.86em]">{node}</code>
    if (p.del) node = <del className="decoration-muted">{node}</del>
    if (p.em) node = <em>{node}</em>
    if (p.strong) node = <strong className="font-semibold">{node}</strong>
    if (p.href) {
      node = (
        <a href={p.href} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline decoration-accent/40 underline-offset-2 hover:decoration-accent">
          {node}
        </a>
      )
    }
    return (
      <span key={p.start}>
        {node}
        {outside && pills}
      </span>
    )
  }
  const line = (ps: Piece[]) => ps.map(text)

  const list = (items: (ListItem & { runs: Piece[] })[]) => {
    const build = (i: number, depth: number): [ReactNode, number] => {
      const first = items[i]
      const lis: { key: number; content: ReactNode; sub: ReactNode[] }[] = []
      while (i < items.length && items[i].depth >= depth) {
        if (items[i].depth > depth) {
          const [sub, j] = build(i, items[i].depth)
          if (lis.length) lis[lis.length - 1].sub.push(sub)
          else lis.push({ key: i, content: null, sub: [sub] })
          i = j
          continue
        }
        if (items[i].ordered !== first.ordered) break
        lis.push({ key: i, content: line(items[i].runs), sub: [] })
        i++
      }
      const children = lis.map((li) => (
        <li key={li.key} className="pl-1 marker:text-muted">
          {li.content}
          {li.sub}
        </li>
      ))
      const cls = 'mt-1 space-y-1 pl-6 first:mt-0'
      return [
        first.ordered ? (
          <ol key={`l${i}`} start={first.num || 1} className={`list-decimal ${cls}`}>
            {children}
          </ol>
        ) : (
          <ul key={`l${i}`} className={`list-disc ${cls}`}>
            {children}
          </ul>
        ),
        i,
      ]
    }
    const out: ReactNode[] = []
    for (let i = 0; i < items.length; ) {
      const [node, j] = build(i, items[i].depth)
      out.push(node)
      i = j
    }
    return out
  }

  const alignCls = { left: 'text-left', center: 'text-center', right: 'text-right' } as const

  return (
    <div className="space-y-3">
      {pieced.map((b, k) => {
        switch (b.type) {
          case 'p':
            return <p key={k}>{line(b.runs as Piece[])}</p>
          case 'h':
            return (
              <p key={k} role="heading" aria-level={Math.min(6, b.level + 2)} className="pt-1 font-sans text-[0.9688rem] font-semibold leading-6">
                {line(b.runs as Piece[])}
              </p>
            )
          case 'quote':
            return (
              <blockquote key={k} className="border-l-2 border-line pl-3.5 text-fg/80">
                {line(b.runs as Piece[])}
              </blockquote>
            )
          case 'code':
            return (
              <pre key={k} className="overflow-x-auto rounded-lg border border-line bg-fg/[0.04] px-3.5 py-2.5 font-mono text-[0.7812rem] leading-5">
                {(b.runs as Piece[]).map((p) => (
                  <span key={p.start}>{p.text}</span>
                ))}
              </pre>
            )
          case 'hr':
            return <hr key={k} className="border-line" />
          case 'math':
            return <div key={k}>{line(b.runs as Piece[])}</div>
          case 'list':
            return <div key={k}>{list(b.items as (ListItem & { runs: Piece[] })[])}</div>
          case 'table': {
            const t = b as Omit<Extract<Block, { type: 'table' }>, 'head' | 'rows'> & { head: Piece[][]; rows: Piece[][][] }
            const cols = Math.max(t.head.length, ...t.rows.map((r) => r.length))
            const cell = (c: Piece[] | undefined, j: number, Tag: 'th' | 'td') => (
              <Tag key={j} className={`border-b border-line px-3 py-2 align-top ${alignCls[t.align[j] ?? 'left']} ${Tag === 'th' ? 'font-semibold text-fg' : ''}`}>
                {c ? line(c) : null}
              </Tag>
            )
            return (
              <div key={k} className="overflow-x-auto rounded-lg border border-line">
                <table className="w-full border-collapse font-sans text-[0.8438rem] leading-[1.3125rem] [&_tr:last-child_td]:border-b-0">
                  <thead className="bg-fg/[0.04]">
                    <tr>{Array.from({ length: cols }, (_, j) => cell(t.head[j], j, 'th'))}</tr>
                  </thead>
                  <tbody>
                    {t.rows.map((r, ri) => (
                      <tr key={ri}>{Array.from({ length: cols }, (_, j) => cell(r[j], j, 'td'))}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          }
        }
      })}
    </div>
  )
}
