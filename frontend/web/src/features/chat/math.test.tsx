import { render, waitFor } from '@testing-library/react'
import katex from 'katex'
import { describe, expect, it } from 'vitest'
import { inline, joinSegments, parse, type Run } from './markdown'
import { closeTeX, quoteRuns, quoteTeX, renderTeX, stripLabels, tryTeX } from './katexRender'
import { MathText, QuoteText, TeX } from './TeX'

const maths = (runs: Run[]) => runs.filter((r) => r.math).map((r) => [r.math, r.text])

describe('math in answers', () => {
  it('drops \\label so KaTeX does not print it as an error', () => {
    expect(stripLabels('x = 1, \\label{eq:generate}')).toBe('x = 1, ')
    expect(stripLabels('x \\label{eq:gen')).toBe('x ')
    const html = renderTeX(katex, '\\hat{z}_H = z_L, \\label{eq:generate}', true)
    expect(html).not.toContain('katex-error')
    expect(html).not.toContain('label')
  })

  it('reads inline \\( \\), $ and displayed \\[ \\], $$, \\begin{env} with source offsets', () => {
    const src = 'Loss \\(\\mathcal{L}_{ID}\\) and $x^2$ then \\[a+b\\] and $$c$$ and \\begin{aligned} a &= b \\end{aligned}.'
    const runs = inline(src, 0)
    expect(maths(runs)).toEqual([
      ['inline', '\\mathcal{L}_{ID}'],
      ['inline', 'x^2'],
      ['display', 'a+b'],
      ['display', 'c'],
      ['display', '\\begin{aligned} a &= b \\end{aligned}'],
    ])
    for (const r of runs) expect(src.slice(r.start, r.start + r.text.length)).toBe(r.text)
  })

  it('boxes a whole equation written inline, keeps symbols and short terms inline', () => {
    const src =
      'Losses \\( \\mathcal{L}_{\\text{CE}}^{H} = -\\frac{1}{K} \\sum_{i=1}^K y_{i,j} \\log (p_{i,j}^h) \\) and \\( \\mathcal{L}_{\\text{CE}} \\), half \\(\\frac{1}{2}\\), \\(a = b\\), $\\sum_i x_i \\le 1$.'
    expect(maths(inline(src, 0)).map(([kind]) => kind)).toEqual(['display', 'inline', 'inline', 'inline', 'display'])
    // While streaming, it is boxed as soon as it reads as an equation.
    expect(maths(inline('so \\( L = \\frac{1}{K', 0, true))).toEqual([['display', ' L = \\frac{1}{K']])
  })

  it('keeps the period after a displayed equation, and its citation pill, inside the box', () => {
    const runs = inline('defined as \\[ L = (a + b) / 2 \\]. Next \\[ c \\].5 and \\[ d \\], so', 0)
    expect(runs.filter((r) => r.math).map((r) => r.punct)).toEqual(['.', undefined, ','])
    expect(runs.map((r) => (r.math ? '' : r.text)).join('|')).toBe('defined as || Next ||.5 and || so')
  })

  it('links bare web addresses, without the sentence punctuation after them', () => {
    const links = (src: string) => inline(src, 0).filter((r) => r.href).map((r) => [r.text, r.href])
    expect(links('Released at https://github.com/jkwang28/OSDFace.')).toEqual([['https://github.com/jkwang28/OSDFace', 'https://github.com/jkwang28/OSDFace']])
    expect(links('(see https://x.org/a_b), and https://en.wikipedia.org/wiki/Foo_(bar)!')).toEqual([
      ['https://x.org/a_b', 'https://x.org/a_b'],
      ['https://en.wikipedia.org/wiki/Foo_(bar)', 'https://en.wikipedia.org/wiki/Foo_(bar)'],
    ])
    expect(links('not a link: https://localhost or xhttps://a.com or `https://a.com`')).toEqual([])
    expect(links('[the repo](https://github.com/a/b) here')).toEqual([['the repo', 'https://github.com/a/b']])
    const src = 'Go to https://a.com/x now'
    const r = inline(src, 0).find((x) => x.href)!
    expect(src.slice(r.start, r.start + r.text.length)).toBe(r.text) // source offsets still line up
  })

  it('reads \\[ \\] that lost their backslashes as displayed math, brackets inside kept', () => {
    const src = 'given by: [\n\\begin{aligned} L = \\left [\\log x \\right ] \\end{aligned}\n] and [ \\mathcal{L}_\\mathcal{G} = -\\mathbb{E}_t \\left[ y \\right] ].'
    expect(maths(inline(src, 0))).toEqual([
      ['display', '\n\\begin{aligned} L = \\left [\\log x \\right ] \\end{aligned}\n'],
      ['display', ' \\mathcal{L}_\\mathcal{G} = -\\mathbb{E}_t \\left[ y \\right] '],
    ])
    expect(maths(inline('see [the repo](https://a.com) and [1] and [ x ]', 0))).toEqual([]) // links, refs, plain brackets
  })

  it('shows a line of LaTeX written without delimiters as displayed math, never a prose line', () => {
    const eq = '\\mathcal{L}_{\\text{total}} = \\mathcal{L}_{\\text{VQ}} + \\lambda _{\\text{assoc}} \\cdot \\mathcal{L}_{\\text{assoc}}'
    expect(maths(inline(eq, 0))).toEqual([['display', eq]])
    expect(maths(inline(`expressed as\n${eq}`, 0))).toEqual([['display', eq]])
    expect(maths(inline('\\textbf is a command = it bolds text', 0))).toEqual([]) // prose words outside commands
    expect(maths(inline('mid-line \\alpha = 1 stays text', 0))).toEqual([])
  })

  it('leaves prices and escaped dollars as text', () => {
    expect(maths(inline('It costs $5 and $10, or $5-$10.', 0))).toEqual([])
    expect(inline('Pay \\$3 now', 0).map((r) => r.text).join('')).toBe('Pay $3 now')
  })

  it('keeps underscores and stars inside math out of emphasis', () => {
    const runs = inline('see \\(y_{i,j} * p_i\\) here', 0)
    expect(runs.some((r) => r.em || r.strong)).toBe(false)
    expect(maths(runs)).toEqual([['inline', 'y_{i,j} * p_i']])
  })

  it('reads a displayed equation over several lines as one block, rows intact', () => {
    const src = 'Defined as:\n\\[\n\\begin{aligned} a &= b \\\\\nc &= d \\end{aligned}\n\\]\nwhere a is x.'
    const blocks = parse(src)
    expect(blocks.map((b) => b.type)).toEqual(['p', 'math', 'p'])
    const m = blocks[1]
    if (m.type !== 'math') throw new Error('no math block')
    expect(maths(m.runs)).toEqual([['display', ' \\begin{aligned} a &= b \\\\ c &= d \\end{aligned} ']])
  })

  it('reads an unclosed equation as open math while streaming, and as text once finished', () => {
    const runs = inline('Loss \\(\\mathcal{L', 0, true)
    expect(runs.map((r) => [r.text, r.math, r.open])).toEqual([
      ['Loss ', undefined, undefined],
      ['\\mathcal{L', 'inline', true],
    ])
    expect(inline('Loss \\(\\mathcal{L', 0, false).map((r) => r.text).join('')).toContain('\\mathcal')
  })

  it('closes unfinished TeX so it parses', () => {
    expect(closeTeX('\\frac{1}{K')).toBe('\\frac{1}{K}')
    expect(closeTeX('\\begin{aligned} a &= \\left( b')).toBe('\\begin{aligned} a &= \\left( b\\right.\\end{aligned}')
    expect(closeTeX('x_')).toBe('x')
    expect(closeTeX('a \\\\')).toBe('a ')
    expect(closeTeX('a + \\fra')).toBe('a + ')
    expect(closeTeX('L}_{\\text {CE}}')).toBe('{L}_{\\text {CE}}')
    expect(closeTeX('\\{ a')).toBe('\\{ a')
    for (const t of ['\\frac{1}{K', '\\begin{aligned} a &= \\left( b', 'L}_{\\text {CE}}']) expect(tryTeX(katex, closeTeX(t))).toContain('katex')
  })

  it('puts a displayed equation segment on its own lines when joined', () => {
    expect(joinSegments(['It is defined as follows.', '\\[a+b\\]']).source).toBe('It is defined as follows.\n\n\\[a+b\\]')
  })

  it('renders with KaTeX and refuses links from untrusted TeX', async () => {
    expect(renderTeX(katex, '\\frac{1}{K}', false)).toContain('katex')
    const link = renderTeX(katex, '\\href{javascript:alert(1)}{x}', false)
    expect(link).not.toMatch(/<a\b|href=/) // shown as an error, never a link (the source stays in the annotation)
    const { container } = render(<TeX tex="x^2" display />)
    await waitFor(() => expect(container.querySelector('.katex-display')).not.toBeNull())
  })
  it('puts a displayed equation in a bordered box with its citation pills inside', async () => {
    const { container } = render(<TeX tex="a=b" display after={<span data-testid="pill">1</span>} />)
    await waitFor(() => expect(container.querySelector('.ad-eq .katex-display')).not.toBeNull())
    expect(container.querySelector('.ad-eq .ad-eq-pills [data-testid="pill"]')).not.toBeNull()
  })

  it('typesets inline math in the suggestion line', async () => {
    const { container } = render(<MathText text="Want the loss \(\mathcal{L}_{\text{assoc}}\) too?" />)
    await waitFor(() => expect(container.querySelector('.katex')).not.toBeNull())
    expect(container.textContent).toContain('Want the loss')
  })

  it('typesets raw LaTeX quotes from a PDF text layer, and keeps broken ones as written', async () => {
    const quote =
      'defined as \\begin {aligned} \\mathcal {L}_{\\text {CE}}^{H} &= -\\frac {1}{K} \\sum _{i=1}^K y_{i,j} \\log (p_{i,j}^h), \\\\ x &= y \\end {aligned}'
    const runs = quoteRuns(quote)!
    expect(runs[0]).toEqual({ text: 'defined as ', tex: false })
    expect(tryTeX(katex, runs[1].text)).toContain('katex')
    expect(quoteRuns('Plain words only')).toBeNull()
    expect(tryTeX(katex, '\\frac {1}{')).toBeNull()
    const { container } = render(<QuoteText quote={quote} />)
    await waitFor(() => expect(container.querySelector('.katex')).not.toBeNull())
  })

  it('typesets a quote cut mid-formula at both ends', async () => {
    const quote = '{L}_{\\text {CE}}^{H} &= -\\frac {1}{K} \\sum _{i=1}^K y_{i,j} \\log (p_{i,j}^h), \\\\ \\mathcal {L}_{\\text'
    const runs = quoteRuns(quote)!
    expect(runs.map((r) => r.tex)).toEqual([true])
    expect(quoteTeX(katex, runs[0].text)?.html).toContain('katex')
    const { container } = render(<QuoteText quote={quote} />)
    await waitFor(() => expect(container.querySelector('.katex')).not.toBeNull())
    expect(container.textContent).not.toContain('\\frac')
  })

  it('typesets each formula in a passage that mixes prose and formulas, and drops no words', async () => {
    const quote =
      '…{L}_{\\text {CE}}^{H} + \\mathcal {L}_{\\text {CE}}^{L} \\right ) / 2. (10) The overall loss for the VRE can be expressed as \\mathcal {L}_{\\text {total}} = \\mathcal {L}_{\\text {VQ}} + \\lambda _{\\text {assoc}} \\cdot \\mathcal {L}_{\\text {assoc}}, (11) where λassoc is set to 0.'
    expect(quoteRuns(quote)!.map((r) => [r.tex, r.text.trim().split(' ')[0]])).toEqual([
      [false, '…'],
      [true, '{L}_{\\text'],
      [false, 'The'],
      [true, '\\mathcal'],
      [false, 'where'],
    ])
    const { container } = render(<QuoteText quote={quote} />)
    await waitFor(() => expect(container.querySelectorAll('.katex')).toHaveLength(2))
    expect(container.textContent).toContain('The overall loss for the VRE can be expressed as')
    expect(container.textContent).toContain('where λassoc is set to 0.')
    expect(container.textContent).not.toMatch(/\\(mathcal|right)/) // the cut start (a \\right without its \\left) too
  })
})
