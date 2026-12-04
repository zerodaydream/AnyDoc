import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { applyEvent, startAnswer } from './answerReducer'
import { clampLevel, formatSeconds, formatTokens } from './modelChoice'
import { ThinkingBlock } from './ThinkingBlock'

describe('thinking in the answer stream', () => {
  it('accumulates reasoning, ends the thinking phase at the first answer text, and resets', () => {
    vi.spyOn(Date, 'now').mockReturnValueOnce(1_000).mockReturnValueOnce(4_200)
    let a = applyEvent(startAnswer('q'), { event: 'meta', data: { message_id: 'm', route: 'full_context', blocks: 3, thinking: 'high' } })
    a = applyEvent(a, { event: 'thinking_delta', data: { text: 'Looking for ' } })
    a = applyEvent(a, { event: 'thinking_delta', data: { text: 'the passage.' } })
    expect(a.reasoning).toBe('Looking for the passage.')
    a = applyEvent(a, { event: 'text_delta', data: { segment: 0, text: 'Answer' } })
    expect(a.thinkingMs).toBe(3_200)
    a = applyEvent(a, { event: 'reset', data: {} })
    expect(a).toMatchObject({ reasoning: '', thinkingMs: null, segments: [] })
    vi.restoreAllMocks()
  })
})

describe('follow-ups in the answer stream', () => {
  it('keeps the latest follow-ups and drops them on reset', () => {
    let a = applyEvent(startAnswer('q'), { event: 'followups', data: { questions: ['What next?', 'Why?'] } })
    expect(a.followups).toEqual(['What next?', 'Why?'])
    a = applyEvent(a, { event: 'reset', data: {} })
    expect(a.followups).toEqual([])
  })
})

describe('ThinkingBlock', () => {
  it('shows a live state, then a collapsed summary that expands to the reasoning', { timeout: 20_000 }, async () => {
    const { rerender } = render(<ThinkingBlock text={'Step one.\nStep two.'} live startedAt={Date.now()} />)
    expect(screen.getByText('Thinking')).toBeInTheDocument()
    // The latest line is previewed while live, revealed at the answer's steady pace (smoothReveal.ts).
    expect(await screen.findByText('Step two.', {}, { timeout: 9000 })).toBeInTheDocument()

    rerender(<ThinkingBlock text={'Step one.\nStep two.'} live={false} ms={4_200} />)
    expect(screen.getByText('for 4.2s')).toBeInTheDocument()
    expect(screen.queryByText(/Step one/)).toBeNull() // collapsed by default
    await userEvent.click(screen.getByRole('button', { expanded: false }))
    expect(await screen.findByText(/Step one\.\s+Step two\./, {}, { timeout: 9000 })).toBeInTheDocument()
    expect(screen.getByText(/Only the answer below is checked/)).toBeInTheDocument()
  })

  it('renders summary headings and bold without showing markdown', async () => {
    render(<ThinkingBlock text={'**Finding the section**\n\nIt is labeled **5.3**.'} live={false} ms={1_500} />)
    await userEvent.click(screen.getByRole('button', { expanded: false }))
    expect(screen.getByText('Finding the section')).toHaveClass('font-medium')
    expect(screen.getByText('5.3').tagName).toBe('STRONG')
    expect(screen.queryByText(/\*\*/)).toBeNull()
  })
})

describe('formatting', () => {
  it.each([
    [1_048_576, '1M tokens'],
    [131_072, '128K tokens'],
    [null, 'limit unknown'],
  ])('formatTokens(%s) = %s', (n, want) => expect(formatTokens(n)).toBe(want))
  it('formats seconds', () => {
    expect(formatSeconds(4_210)).toBe('4.2s')
    expect(formatSeconds(42_600)).toBe('43s')
  })
})

describe('clampLevel (mirrors the backend)', () => {
  it.each([
    ['minimal', ['low', 'medium', 'high'], 'low'],
    ['xhigh', ['low', 'medium', 'high'], 'high'],
    ['medium', ['low', 'high'], 'low'],
    ['high', ['low', 'medium', 'high', 'xhigh'], 'high'],
  ])('%s within %j -> %s', (lvl, sup, want) => expect(clampLevel(lvl, sup)).toBe(want))
})

describe('reasoning before the answer', () => {
  it('holds an answer that arrived with its reasoning until the reasoning is on screen', { timeout: 20_000 }, async () => {
    const { AssistantMessage } = await import('./AssistantMessage')
    // Groq sends the whole reasoning and the answer within a few hundred ms of each other.
    render(
      <AssistantMessage
        id="m-hold"
        live
        status="streaming"
        reasoning={'Checking block b1.\nRevenue is stated there.'}
        thinkingStartedAt={Date.now()}
        thinkingMs={200}
        segments={[{ text: 'Revenue was $4.2M.', citations: [] }]}
      />,
    )
    const answer = () => screen.getByRole('article').textContent ?? ''
    expect(screen.getByText('Thinking')).toBeInTheDocument() // still shown as thinking, not "Thought"
    expect(answer()).not.toContain('Revenue was') // the answer waits
    await waitFor(() => expect(answer()).toContain('Revenue was'), { timeout: 9000 })
  })
})
