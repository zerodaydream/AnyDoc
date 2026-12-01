import { describe, expect, it } from 'vitest'
import { inline, joinSegments, parse, stableCut, type Run } from './markdown'

const plain = (runs: Run[]) => runs.map((r) => r.text).join('')

describe('markdown parse', () => {
  it('reads a GFM table with alignment, keeping source offsets', () => {
    const src = 'Terms:\n\n| Term | Definition |\n|:-----|-----------:|\n| SCoTT | Submission Component Tracking Tool |\n| PSUR | Periodic report |'
    const [p, t] = parse(src)
    expect(p).toMatchObject({ type: 'p' })
    if (t.type !== 'table') throw new Error('no table')
    expect(t.align).toEqual(['left', 'right'])
    expect(t.head.map(plain)).toEqual(['Term', 'Definition'])
    expect(t.rows.map((r) => r.map(plain))).toEqual([
      ['SCoTT', 'Submission Component Tracking Tool'],
      ['PSUR', 'Periodic report'],
    ])
    const run = t.rows[0][1][0]
    expect(src.slice(run.start, run.start + run.text.length)).toBe(run.text)
  })

  it('lets a table interrupt a paragraph and ends it at the first line without a pipe', () => {
    const blocks = parse('Here are the rows:\n| A | B |\n| - | - |\n| 1 | 2 |\nAfter the table.')
    expect(blocks.map((b) => b.type)).toEqual(['p', 'table', 'p'])
  })

  it('reads lists, nesting and ordered starts', () => {
    const [l] = parse('3. one\n4. two\n   - sub\n')
    if (l.type !== 'list') throw new Error('no list')
    expect(l.items.map((i) => [i.depth, i.ordered, i.num, plain(i.runs)])).toEqual([
      [0, true, 3, 'one'],
      [0, true, 4, 'two'],
      [1, false, 0, 'sub'],
    ])
  })

  it('reads headings, quotes, rules and fenced code', () => {
    expect(parse('## Title\n\n> said\n\n---\n\n```\nx = 1\n```').map((b) => b.type)).toEqual(['h', 'quote', 'hr', 'code'])
  })
})

describe('markdown inline', () => {
  it('styles bold, italic, code, strikethrough and safe links; offsets point at the text', () => {
    const src = 'a **b** *c* `d` ~~e~~ [f](https://x.test) [g](javascript:alert(1)) snake_case_name'
    const runs = inline(src, 0)
    expect(runs.find((r) => r.text === 'b')?.strong).toBe(true)
    expect(runs.find((r) => r.text === 'c')?.em).toBe(true)
    expect(runs.find((r) => r.text === 'd')?.code).toBe(true)
    expect(runs.find((r) => r.text === 'e')?.del).toBe(true)
    expect(runs.find((r) => r.text === 'f')?.href).toBe('https://x.test')
    expect(runs.some((r) => r.href?.startsWith('javascript'))).toBe(false) // unsafe link stays text
    expect(plain(runs)).toContain('snake_case_name')
    for (const r of runs) expect(src.slice(r.start, r.start + r.text.length)).toBe(r.text)
  })

  it('keeps an unclosed marker as written once finished, hides it while streaming', () => {
    expect(plain(inline('5 ** 2 and **open', 0))).toBe('5 ** 2 and **open')
    const live = inline('see **open wor', 0, true)
    expect(plain(live)).toBe('see open wor')
    expect(live[1]).toMatchObject({ text: 'open wor', strong: true })
  })
})

describe('joining segments', () => {
  it('runs prose on, puts rows on their own lines and blank lines around blocks', () => {
    const { source, starts } = joinSegments(['First.', 'Second.', '| A | B |\n| - | - |', '| 1 | 2 |', 'After.', ''])
    expect(source).toBe('First. Second.\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\nAfter.')
    expect(starts).toEqual([0, 7, 16, 36, 47, 53])
  })
})

describe('stable cut while streaming', () => {
  it('holds a table until its separator row and each row until its line ends', () => {
    expect(stableCut('Intro.\n\n| Term | Def')).toBe('Intro.\n\n')
    expect(stableCut('Intro.\n\n| Term | Def |\n')).toBe('Intro.\n\n')
    expect(stableCut('Intro.\n\n| Term | Def |\n|---|---|\n| A | b')).toBe('Intro.\n\n| Term | Def |\n|---|---|\n')
    expect(stableCut('Steps:\n- ')).toBe('Steps:\n')
    expect(stableCut('Plain words so fa')).toBe('Plain words so fa')
  })
})
