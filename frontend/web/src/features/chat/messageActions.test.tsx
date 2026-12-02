import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Citation } from '../../lib/api'
import { numbered } from './answerReducer'
import { answerText } from './answerText'
import { UserTurn } from './MessageActions'

const cite = (quote: string, ref: string): Citation =>
  ({ block_id: 'b', quote, page: 1, ref, location: { kind: 'pdf', regions: [] }, match: 'exact', score: 100, flags: [] }) as Citation

let copied: string[] = []
beforeEach(() => {
  copied = []
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn(async (t: string) => void copied.push(t)) } })
})

describe('copying an answer', () => {
  it('keeps verified sentences with [n] markers, then the quoted sources; drops retracted text', () => {
    const segs = numbered([
      { text: 'Revenue was $4.2M.', citations: [cite('Revenue was $4.2M in Q3', 'Page 3')] },
      { text: 'A guess.', citations: [], retracted: 'unsupported' },
      { text: 'Costs fell.', citations: [cite('costs fell 5%', 'Page 4')] },
    ])
    expect(answerText(segs)).toBe(
      'Revenue was $4.2M. [1] Costs fell. [2]\n\nSources\n[1] Page 3: “Revenue was $4.2M in Q3”\n[2] Page 4: “costs fell 5%”',
    )
    expect(answerText(numbered([{ text: 'Hello.', citations: [] }]))).toBe('Hello.') // no sources section
  })
})

describe('a question', () => {
  it('copies its text', async () => {
    render(<UserTurn text="What was Q3 revenue?" />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(copied).toEqual(['What was Q3 revenue?'])
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull() // not editable without onEdit (e.g. while answering)
  })

  it('edits in place: Save asks the new text, Cancel and Esc keep the old one', async () => {
    const onEdit = vi.fn()
    render(<UserTurn text="Q3 revenue?" onEdit={onEdit} />)
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const box = screen.getByRole('textbox', { name: 'Edit your question' })
    expect(box).toHaveFocus()
    expect(box).toHaveValue('Q3 revenue?')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByText('Q3 revenue?')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.keyboard('{Escape}')
    expect(onEdit).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const again = screen.getByRole('textbox', { name: 'Edit your question' })
    await userEvent.clear(again)
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled() // empty can't be saved
    await userEvent.type(again, 'Q2 revenue?{Enter}')
    expect(onEdit).toHaveBeenCalledWith('Q2 revenue?')
  })
})
