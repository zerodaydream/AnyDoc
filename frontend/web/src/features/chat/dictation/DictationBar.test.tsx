import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DictationBar, DictationText } from './DictationBar'

describe('DictationBar', () => {
  it('cancels and stops while live', async () => {
    const onCancel = vi.fn()
    const onStop = vi.fn()
    render(<DictationBar phase="live" analyser={null} startedAt={performance.now()} onCancel={onCancel} onStop={onStop} />)
    await userEvent.click(screen.getByRole('button', { name: 'Cancel Dictation' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm Dictation' }))
    expect(onCancel).toHaveBeenCalledOnce()
    expect(onStop).toHaveBeenCalledOnce()
    expect(screen.getByText('0:00')).toBeInTheDocument()
  })

  it('cannot stop twice: the stop button waits while the final text comes back', () => {
    render(<DictationBar phase="finishing" analyser={null} startedAt={0} onCancel={() => {}} onStop={() => {}} />)
    expect(screen.getByRole('button', { name: 'Confirm Dictation' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel Dictation' })).toBeEnabled()
  })
})

describe('DictationText', () => {
  it('fades in spoken words only, and a revised word fades in again', () => {
    const { container, rerender } = render(<DictationText base="Typed " spoken="list every result" />)
    const fading = () => [...container.querySelectorAll('.ad-word')].map((n) => n.textContent)
    expect(fading()).toEqual(['list', 'every', 'result'])
    expect(container.textContent).toBe('Typed list every result')
    const every = container.querySelectorAll('.ad-word')[1]
    rerender(<DictationText base="Typed " spoken="list every risk" />)
    expect(container.querySelectorAll('.ad-word')[1]).toBe(every) // unchanged word: same node, no replay
    expect(fading()[2]).toBe('risk')
  })

  it('shows Listening… until the first word', () => {
    render(<DictationText base="" spoken="" />)
    expect(screen.getByText('Listening…')).toBeInTheDocument()
  })
})
