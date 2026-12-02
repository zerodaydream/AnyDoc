import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { UserTurn } from './MessageActions'
import { RewriteMenu } from './RewriteMenu'

describe('rewriting an answer', () => {
  it('offers more detail, shorter and simpler; picking one closes the menu', async () => {
    const onPick = vi.fn()
    render(<RewriteMenu onPick={onPick} />)
    await userEvent.click(screen.getByRole('button', { name: 'Rewrite answer' }))
    const items = screen.getAllByRole('menuitem')
    expect(items.map((b) => b.textContent)).toEqual(['More detail', 'Shorter', 'Simpler'])
    expect(items[1]).toHaveAttribute('title', 'Just the key points')
    expect(items[0]).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}{Enter}')
    expect(onPick).toHaveBeenCalledWith('shorter')
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('Esc closes the menu without picking', async () => {
    const onPick = vi.fn()
    render(<RewriteMenu onPick={onPick} />)
    await userEvent.click(screen.getByRole('button', { name: 'Rewrite answer' }))
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(onPick).not.toHaveBeenCalled()
  })

  it('marks the new turn with the style asked for, and does not offer Edit on it', () => {
    render(<UserTurn text="What was Q3 revenue?" style="simpler" onEdit={vi.fn()} />)
    expect(screen.getByText('Simpler')).toBeInTheDocument()
    expect(screen.getByText('What was Q3 revenue?')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })
})
