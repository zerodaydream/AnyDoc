import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Citation } from '../../lib/api'
import { useUi } from '../../stores/ui'
import { AssistantMessage } from './AssistantMessage'
import { WAIT_LINES } from './waitLines'

const cite: Citation = {
  block_id: 'pdf:4:2:ab',
  quote: 'Revenue for the third quarter was $4.2M',
  page: 4,
  location: { kind: 'pdf', regions: [{ page: 4, rects: [[72, 660, 300, 690]] }, { page: 5, rects: [[72, 700, 300, 720]] }] },
  match: 'exact',
  score: 100,
  flags: [],
}

describe('AssistantMessage', () => {
  beforeEach(() => useUi.setState({ active: null, mobileTab: 'chat' }))

  it('renders citations and activates the viewer on click', async () => {
    render(<AssistantMessage id="m1" status="answered" segments={[{ text: 'Q3 revenue was $4.2M.', citations: [cite] }]} />)
    await userEvent.click(screen.getByRole('button', { name: 'Citation 1, page 4' }))
    const active = useUi.getState().active
    expect(active?.key).toBe('m1:1')
    expect(active?.citation.location.regions).toHaveLength(2)
    expect(useUi.getState().mobileTab).toBe('document')
    expect(screen.getByText(/third quarter was \$4\.2M/)).toBeInTheDocument()
  })

  it('puts the pill of a sentence ending in a displayed equation inside its box, with the period', async () => {
    const { container } = render(<AssistantMessage id="eq" status="answered" segments={[{ text: 'It is defined as \\[ L = (a + b) / 2 \\].', citations: [cite] }]} />)
    await waitFor(() => expect(container.querySelector('.ad-eq .katex')).not.toBeNull())
    expect(container.querySelector('.ad-eq [aria-label^="Citation 1"]')).not.toBeNull()
    expect(container.querySelector('.ad-eq .katex')?.textContent).toContain('.')
    const outside = container.querySelector('article p')!.cloneNode(true) as HTMLElement
    outside.querySelectorAll('.ad-eq').forEach((e) => e.remove())
    expect(outside.textContent?.trim()).toBe('It is defined as') // no stray period under the box
  })

  it('lets a long web address wrap after its slashes, never right after https://', () => {
    const { container } = render(<AssistantMessage id="u1" status="answered" segments={[{ text: 'Code at https://github.com/jkwang28/OSDFace', citations: [cite] }]} />)
    const link = container.querySelector('a[href="https://github.com/jkwang28/OSDFace"]')!
    expect(link.textContent).toBe('https://github.com/jkwang28/OSDFace')
    expect(link.querySelectorAll('wbr')).toHaveLength(2) // after "github.com/" and "jkwang28/"
    expect(link.querySelector('wbr')?.parentElement?.textContent).toBe('https://github.com/')
    expect(link.querySelector('button')).toBeNull() // its citation pill follows the link, never inside it
    expect(container.querySelector('[aria-label^="Citation 1"]')).not.toBeNull()
  })

  it('keeps the last word and its citation pills together', () => {
    const { container } = render(
      <AssistantMessage id="m5" status="answered" segments={[{ text: 'Adam was used to train it.', citations: [cite, cite] }]} />,
    )
    const run = container.querySelector('.whitespace-nowrap')!
    expect(run.textContent).toBe('it.12')
    expect(container.textContent).toContain('Adam was used to train it.12')
  })

  it('renders a Markdown table with each citation on the row its quote came from', () => {
    const c = (quote: string): Citation => ({ ...cite, quote })
    const table = '| Term | Definition |\n|------|-----------|\n| Request | GRASP Record with Unique ID |\n| PSUR/PBRER | Periodic Safety Update Report |'
    const { container } = render(
      <AssistantMessage
        id="t1"
        status="answered"
        segments={[
          { text: 'Here are the rows from the glossary:', citations: [] },
          { text: table, citations: [c('Periodic Safety Update Report/Periodic Benefit Risk Evaluation Report'), c('GRASP Record with Unique ID. It could be a request')] },
        ]}
      />,
    )
    expect(container.querySelectorAll('th')).toHaveLength(2)
    const rows = [...container.querySelectorAll('tbody tr')]
    expect(rows.map((r) => r.querySelector('td')?.textContent)).toEqual(['Request', 'PSUR/PBRER'])
    expect(rows[0].textContent).toContain('GRASP Record with Unique ID2')
    expect(rows[1].textContent).toContain('Periodic Safety Update Report1')
    expect(container.textContent).not.toContain('|')
  })

  it('shows no caret while streaming', () => {
    const { container } = render(<AssistantMessage id="c1" status="streaming" segments={[{ text: 'Partly there', citations: [] }]} />)
    expect(container.querySelector('.ad-caret')).toBeNull()
  })

  it('offers follow-up questions under the latest finished answer, and asks one when clicked', async () => {
    const segs = [{ text: 'Revenue was $4.2M.', citations: [cite] }]
    const asks = ['How did costs change?', 'Who audited the figures?', 'What was Q2 revenue?']
    const onAsk = vi.fn()
    const { rerender } = render(<AssistantMessage id="f1" status="streaming" segments={segs} followups={asks} onAsk={onAsk} />)
    expect(screen.queryByRole('navigation', { name: 'Follow-up questions' })).toBeNull() // not while streaming
    rerender(<AssistantMessage id="f1" status="answered" segments={segs} followups={asks} onAsk={onAsk} />)
    const nav = screen.getByRole('navigation', { name: 'Follow-up questions' })
    expect(within(nav).getAllByRole('button').map((b) => b.textContent)).toEqual(asks)
    expect(within(nav).getAllByRole('button')[0]).toHaveClass('hover:underline', 'decoration-dotted')
    await userEvent.click(screen.getByRole('button', { name: 'Who audited the figures?' }))
    expect(onAsk).toHaveBeenCalledWith('Who audited the figures?')
    // An older answer (no onAsk) keeps its follow-ups out of the way.
    rerender(<AssistantMessage id="f1" status="answered" segments={segs} followups={asks} />)
    expect(screen.queryByRole('navigation', { name: 'Follow-up questions' })).toBeNull()
  })

  it('shows an older answer’s saved suggestion under it, not while streaming', () => {
    const segs = [{ text: 'Q3 revenue was $4.2M.', citations: [cite] }]
    const { rerender } = render(<AssistantMessage id="m6" status="streaming" segments={segs} suggestion="Ask how costs changed." />)
    expect(screen.queryByText('Ask how costs changed.')).toBeNull()
    rerender(<AssistantMessage id="m6" status="answered" segments={segs} suggestion="Ask how costs changed." />)
    expect(screen.getByText('Ask how costs changed.')).toBeInTheDocument()
  })

  it('streams a web lookup after an abstention, apart from document citations', async () => {
    const { applyEvent, startAnswer } = await import('./answerReducer')
    let a = startAnswer('What does BLEU stand for?')
    a = applyEvent(a, { event: 'web_searching', data: { query: 'BLEU machine translation full form' } })
    const { rerender, container } = render(<AssistantMessage id="w1" {...a} />)
    expect(screen.getByText('I couldn’t find an answer to this in your document, so I’m checking the web as well.')).toBeInTheDocument()
    expect(screen.getByText(/Searching the web for “BLEU machine translation full form”/)).toBeInTheDocument()

    const web = {
      status: 'answered' as const,
      query: 'BLEU machine translation full form',
      segments: [{ text: 'BLEU stands for Bilingual Evaluation Understudy.', sources: [0] }],
      sources: [
        { title: 'Example reference', uri: 'https://example.org/bleu', domain: 'example.org' },
        { title: 'Unused', uri: 'https://unused.example', domain: 'unused.example' },
      ],
      search_queries: [],
      engine: 'Tavily',
      note: null,
    }
    a = applyEvent(applyEvent(a, { event: 'web', data: web }), { event: 'done', data: { status: 'insufficient_evidence' } })
    rerender(<AssistantMessage id="w1" {...a} />)
    expect(screen.getByText('BLEU stands for Bilingual Evaluation Understudy.')).toBeInTheDocument()
    expect(screen.getByText('I couldn’t find an answer to this in your document, so I checked the web as well.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Example reference/ })).toHaveAttribute('href', 'https://example.org/bleu')
    expect(screen.queryByText(/Unused/)).toBeNull() // only sources that back a sentence are listed
    expect(screen.queryByRole('button', { name: /^Citation/ })).toBeNull()
    expect(screen.getByText('via Tavily')).toBeInTheDocument()
    expect(container.querySelector('iframe')).toBeNull() // no third-party HTML any more
  })

  it('explains an unavailable web lookup', () => {
    const web = { status: 'unavailable' as const, query: 'q', segments: [], sources: [], search_queries: [], note: 'Web search quota is used up for this API key.' }
    render(<AssistantMessage id="w2" status="insufficient_evidence" segments={[]} web={web} />)
    expect(screen.getByText('Web search quota is used up for this API key.')).toBeInTheDocument()
  })

  it('shows retracted text as removed, never with a citation', () => {
    render(
      <AssistantMessage id="m2" status="partial" segments={[{ text: 'Made-up claim.', citations: [], retracted: 'no_valid_evidence' }]} />,
    )
    expect(screen.getByText(/Made-up claim/)).toHaveClass('line-through')
    expect(screen.queryByRole('button', { name: /Citation/ })).toBeNull()
  })

  it('abstains with closest passages', () => {
    render(
      <AssistantMessage
        id="m3"
        status="insufficient_evidence"
        segments={[]}
        closest={[{ block_id: 'pdf:1:0:aa', page: 1, quote: 'Nearby text', location: cite.location }]}
      />,
    )
    expect(screen.getByText('I couldn’t find an answer to this in your document. Asking it in other words may help.')).toBeInTheDocument()
    expect(screen.getByText(/Nearby text/)).toBeInTheDocument()
  })

  it('flags low-confidence evidence', () => {
    render(<AssistantMessage id="m4" status="answered" segments={[{ text: 'x', citations: [{ ...cite, flags: ['low_confidence'] }] }]} />)
    expect(screen.getByRole('button', { name: 'Citation 1, page 4' })).toHaveClass('text-warn')
  })
})

describe('stopped answers', () => {
  it('keeps only verified sentences and says the response was stopped', async () => {
    const { applyEvent, startAnswer, stopAnswer } = await import('./answerReducer')
    let a = startAnswer('q')
    for (const e of [
      { event: 'meta', data: { message_id: 'm9', user_message_id: 'u9' } },
      { event: 'text_delta', data: { segment: 0, text: 'Revenue was $4.2M.' } },
      { event: 'citation', data: { segment: 0, index: 0, citation: cite } },
      { event: 'text_delta', data: { segment: 1, text: 'Half a sentence' } },
    ])
      a = applyEvent(a, e)
    a = stopAnswer(a)
    expect(a.status).toBe('stopped')
    expect(a.userMessageId).toBe('u9')
    expect(a.segments.map((s) => s.text)).toEqual(['Revenue was $4.2M.'])
    render(<AssistantMessage id="m9" segments={a.segments} status={a.status} />)
    expect(screen.getByText('Response stopped. Only verified sentences are kept.')).toBeInTheDocument()
    expect(screen.queryByText(/Half a sentence/)).toBeNull()
    expect(screen.getByRole('article')).toHaveAttribute('aria-busy', 'false')
  })

  it('shows a plain note when stopped before any answer', () => {
    render(<AssistantMessage id="m8" segments={[]} status="stopped" />)
    expect(screen.getByText('Response stopped.')).toBeInTheDocument()
    expect(screen.queryByText(/Reading through your document/)).toBeNull()
  })
})

describe('waiting for the answer', () => {
  it('walks through plain status lines, without counts, and rests on the last one', async () => {
    vi.useFakeTimers()
    try {
      render(<AssistantMessage id="w9" segments={[]} status="streaming" />)
      expect(screen.getByText(WAIT_LINES[0])).toBeInTheDocument()
      act(() => vi.advanceTimersByTime(2400))
      expect(screen.getByText(WAIT_LINES[1])).toBeInTheDocument()
      for (let k = 0; k < 10; k++) act(() => vi.advanceTimersByTime(2400)) // each line schedules the next
      expect(screen.getByText(WAIT_LINES.at(-1)!)).toBeInTheDocument()
      expect(screen.getByRole('article')).not.toHaveTextContent(/\d/)
    } finally {
      vi.useRealTimers()
    }
  })

  it('gives way to the model’s thoughts as soon as they arrive', () => {
    render(<AssistantMessage id="w10" segments={[]} status="streaming" reasoning="Looking at the table." />)
    expect(screen.queryByText(WAIT_LINES[0])).toBeNull()
  })
})

describe('EveryDoc mark beside the answer', () => {
  const mark = (c: HTMLElement) => c.querySelector('svg.ad-mark')!

  it('thinks before text, streams with text, rests when done', { timeout: 20_000 }, async () => {
    const { container, rerender } = render(<AssistantMessage id="m" status="streaming" segments={[]} live />)
    expect(mark(container).getAttribute('data-state')).toBe('thinking')
    expect(mark(container).hasAttribute('data-enter')).toBe(true)
    rerender(<AssistantMessage id="m" status="streaming" segments={[{ text: 'Q3 revenue', citations: [] }]} live />)
    expect(mark(container).getAttribute('data-state')).toBe('streaming')
    rerender(<AssistantMessage id="m" status="answered" segments={[{ text: 'Q3 revenue.', citations: [] }]} live />)
    // The mark rests once the text on screen has caught up with the text received.
    await waitFor(() => expect(mark(container).getAttribute('data-state')).toBe('idle'), { timeout: 9000 })
    expect(container.querySelector('article')).toHaveTextContent('Q3 revenue.')
  })

  it('reveals streamed text at reading pace, whole words fading in, citations after their sentence', { timeout: 20_000 }, async () => {
    const burst = 'Revenue grew to 4.2 million in the third quarter, driven by new contracts.'
    const cite = { block_id: 'b1', quote: '4.2 million', page: 3, ref: 'page 3', location: { kind: 'pdf', regions: [] }, match: 'exact', score: 100, flags: [] } as unknown as Citation
    const { container, rerender } = render(<AssistantMessage id="smooth" status="streaming" segments={[]} live />)
    rerender(<AssistantMessage id="smooth" status="streaming" segments={[{ text: burst, citations: [cite] }]} live />)
    const shown = () => container.querySelector('article p')?.textContent ?? ''
    expect(shown().length).toBeLessThan(burst.length) // not all at once
    await waitFor(() => expect(shown().trim().length).toBeGreaterThan(0))
    const partial = shown().trim()
    if (partial.length < burst.length) expect(burst.startsWith(partial) && /\s/.test(burst[partial.length] ?? ' ')).toBe(true) // whole words only
    expect(container.querySelector('.ad-word')).not.toBeNull() // new words fade in
    expect(container.querySelector('[aria-label^="Citation 1"]')).toBeNull()
    await waitFor(() => expect(shown()).toContain(burst), { timeout: 9000 }) // animation frames are slow under load
    await waitFor(() => expect(container.querySelector('[aria-label^="Citation 1"]')).not.toBeNull())
  })

  it('stops thinking once the stream ends, and reveals an answer that arrived with the end', { timeout: 20_000 }, async () => {
    // A fast model (Groq) sends its reasoning, then the whole answer and `done` together, while the reasoning is
    // still far from shown: the answer used to stay hidden for good and "Thinking" kept animating.
    const reasoning = Array.from({ length: 30 }, (_, i) => `Reasoning line ${i} about the passage.`).join('\n')
    const props = { id: 'fast', reasoning, thinkingStartedAt: Date.now() - 3000, thinkingMs: 2500, live: true }
    const { container, rerender } = render(<AssistantMessage {...props} status="streaming" segments={[]} />)
    expect(screen.getByText('Thinking')).toBeInTheDocument()
    rerender(<AssistantMessage {...props} status="answered" segments={[{ text: 'The answer is forty two.', citations: [] }]} />)
    expect(screen.queryByText('Thinking')).toBeNull()
    expect(screen.getByText('Thought')).toBeInTheDocument()
    await waitFor(() => expect(container.querySelector('article')).toHaveTextContent('The answer is forty two.'), { timeout: 9000 })
    await waitFor(() => expect(container.querySelector('article')).toHaveAttribute('aria-busy', 'false'), { timeout: 9000 })
  })

  it('does not replay the arrival for saved answers', () => {
    const { container } = render(<AssistantMessage id="m" status="answered" segments={[{ text: 'Done.', citations: [] }]} />)
    expect(mark(container).hasAttribute('data-enter')).toBe(false)
  })
})

describe('failed answers', () => {
  it('show the mark and a readable error, with no empty answer', () => {
    const { container } = render(<AssistantMessage id="m" status="error" segments={[]} error="The AI model is busy right now." />)
    expect(container.querySelector('svg.ad-mark')).not.toBeNull()
    expect(screen.getByRole('alert')).toHaveTextContent('The AI model is busy right now.')
    expect(container.querySelector('article > p:not([role=alert])')).toBeNull()
  })
})
