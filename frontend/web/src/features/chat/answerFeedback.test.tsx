import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../lib/api'
import { AnswerFeedback } from './AnswerFeedback'

let rate: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  rate = vi.spyOn(api, 'rateAnswer').mockImplementation(async (_s, _m, f) => f)
})

describe('rating an answer', () => {
  it('thumbs up says thanks and saves; pressing it again takes it back', async () => {
    const onSaved = vi.fn()
    render(<AnswerFeedback sessionId="s" messageId="m" onSaved={onSaved} />)
    await userEvent.click(screen.getByRole('button', { name: 'Good answer' }))
    expect(rate).toHaveBeenCalledWith('s', 'm', { rating: 'up', reasons: [], note: '' })
    expect(screen.getByRole('status')).toHaveTextContent('Thanks for your feedback')
    expect(screen.getByRole('button', { name: 'Remove rating' })).toHaveAttribute('aria-pressed', 'true')
    expect(onSaved).toHaveBeenLastCalledWith({ rating: 'up', reasons: [], note: '' })

    await userEvent.click(screen.getByRole('button', { name: 'Remove rating' }))
    expect(rate).toHaveBeenLastCalledWith('s', 'm', { rating: null })
    expect(onSaved).toHaveBeenLastCalledWith(null)
    expect(screen.getByRole('button', { name: 'Good answer' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('thumbs down saves at once, then optional reasons and a note can follow', async () => {
    render(<AnswerFeedback sessionId="s" messageId="m" />)
    await userEvent.click(screen.getByRole('button', { name: 'Bad answer' }))
    expect(rate).toHaveBeenCalledWith('s', 'm', { rating: 'down', reasons: [], note: '' })
    const note = screen.getByRole('textbox', { name: 'Tell us more' })
    expect(note).toHaveFocus()
    await userEvent.click(screen.getByRole('button', { name: 'Wrong source' }))
    await userEvent.type(note, 'Page 4, not 3{Enter}')
    expect(rate).toHaveBeenLastCalledWith('s', 'm', { rating: 'down', reasons: ['wrong_source'], note: 'Page 4, not 3' })
    expect(screen.getByRole('status')).toHaveTextContent('Thanks for your feedback')
  })

  it('skipping the card keeps the thumbs down and sends nothing more', async () => {
    render(<AnswerFeedback sessionId="s" messageId="m" />)
    await userEvent.click(screen.getByRole('button', { name: 'Bad answer' }))
    await userEvent.click(screen.getByRole('button', { name: 'Skip' }))
    expect(rate).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Remove rating' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('shows a saved rating, and undoes the press when saving fails', async () => {
    rate.mockRejectedValueOnce(new Error('down'))
    render(<AnswerFeedback sessionId="s" messageId="m" initial={{ rating: 'down', reasons: [], note: '' }} />)
    expect(screen.getByRole('button', { name: 'Remove rating' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(screen.getByRole('button', { name: 'Good answer' }))
    expect(await screen.findByText('Couldn’t save your feedback. Try again.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove rating' })).toHaveAttribute('aria-pressed', 'true') // back to down
  })
})
