import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useAnswering } from '../../stores/answering'
import { useUi } from '../../stores/ui'
import { StopAnswerDialog } from './StopAnswerDialog'

const A = '00000000-0000-4000-8000-00000000000a'
const B = '00000000-0000-4000-8000-00000000000b'

describe('leaving while an answer is written', () => {
  afterEach(() => useAnswering.setState({ stop: null, pending: null }))

  it('asks first; "Stop and leave" stops the answer and switches', async () => {
    useUi.getState().openSession(A, { force: true })
    const stop = vi.fn()
    useAnswering.getState().setStop(stop)
    render(<StopAnswerDialog />)

    useUi.getState().openSession(B)
    expect(useUi.getState().sessionId).toBe(A) // nothing changed yet
    expect(await screen.findByRole('dialog', { name: 'Stop this answer?' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Keep waiting' })).toHaveFocus() // the safe choice is the default

    await userEvent.click(screen.getByRole('button', { name: 'Stop and leave' }))
    expect(stop).toHaveBeenCalledOnce()
    expect(useUi.getState().sessionId).toBe(B)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('"Keep waiting" stays and lets the answer finish', async () => {
    useUi.getState().openSession(A, { force: true })
    const stop = vi.fn()
    useAnswering.getState().setStop(stop)
    render(<StopAnswerDialog />)
    useUi.getState().openSession(null)
    await userEvent.click(await screen.findByRole('button', { name: 'Keep waiting' }))
    expect(stop).not.toHaveBeenCalled()
    expect(useUi.getState().sessionId).toBe(A)
  })

  it('switches straight away when nothing is being written, or for a deleted conversation', () => {
    useUi.getState().openSession(A, { force: true })
    useUi.getState().openSession(B)
    expect(useUi.getState().sessionId).toBe(B)
    useAnswering.getState().setStop(vi.fn())
    useUi.getState().openSession(null, { force: true })
    expect(useUi.getState().sessionId).toBeNull()
    expect(useAnswering.getState().pending).toBeNull()
  })
})
