import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'
import { loadKatex } from './katexRender'

const answers = [
  'The losses are given by: \\begin{aligned} \\mathcal{L}_{CE}^{H} &= -\\frac{1}{K} \\sum_{i=1}^K y_{i,j} \\\\ x &= y \\end{aligned} where y is the label.',
  'Defined as follows.\n\\[\n\\mathcal{L}_{\\text{assoc}} = \\left( a + b \\right) / 2\n\\]\nThat is the target.',
  'The score \\(p_{i,j}^h\\) is along the HQ axis, and $\\lambda$ is set to 0.',
]

describe('math while an answer streams', () => {
  it.each(answers)('never shows TeX source on screen, word by word: %s', async (full) => {
    await loadKatex()
    const { container, rerender } = render(<AnswerMarkdown id="m" segs={[{ text: '', numbered: [] }]} partial animate={false} stillBefore={0} />)
    for (let n = 1; n <= full.length; n++) {
      rerender(<AnswerMarkdown id="m" segs={[{ text: full.slice(0, n), numbered: [] }]} partial animate={false} stillBefore={0} />)
      const shown = [...container.querySelectorAll('*')]
        .filter((el) => !el.closest('.katex'))
        .map((el) => [...el.childNodes].filter((c) => c.nodeType === 3).map((c) => c.textContent).join(''))
        .join('')
      expect(shown, `after ${n} chars`).not.toMatch(/\\[a-zA-Z([]|\$\\/)
    }
    rerender(<AnswerMarkdown id="m" segs={[{ text: full, numbered: [] }]} partial={false} animate={false} stillBefore={0} />)
    expect(container.querySelector('.katex')).not.toBeNull()
  })

  it('builds a displayed equation up before its closer arrives', async () => {
    await loadKatex()
    const part = 'Defined as follows.\n\\[\n\\mathcal{L} = -\\frac{1}{K} \\sum_{i=1}^K y_{i'
    const { container } = render(<AnswerMarkdown id="m" segs={[{ text: part, numbered: [] }]} partial animate={false} stillBefore={0} />)
    const eq = container.querySelector('.ad-eq .katex')
    expect(eq).not.toBeNull()
    expect(eq!.textContent).toContain('K')
  })
})
