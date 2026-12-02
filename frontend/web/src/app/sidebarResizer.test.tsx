import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SidebarResizer } from './SidebarResizer'

describe('resizing the sidebar', () => {
  it('drags, steps with the arrow keys and resets on double-click', () => {
    const onResize = vi.fn()
    render(<SidebarResizer width={300} onResize={onResize} onDragging={vi.fn()} />)
    const edge = screen.getByRole('separator', { name: 'Resize sidebar' })
    expect(edge).toHaveAttribute('aria-valuenow', '300')
    edge.setPointerCapture = vi.fn()
    fireEvent.pointerDown(edge, { clientX: 300, pointerId: 1 })
    fireEvent.pointerMove(edge, { clientX: 360, pointerId: 1 })
    expect(onResize).toHaveBeenLastCalledWith(360)
    fireEvent.pointerUp(edge, { pointerId: 1 })
    fireEvent.keyDown(edge, { key: 'ArrowLeft' })
    expect(onResize).toHaveBeenLastCalledWith(284)
    fireEvent.doubleClick(edge)
    expect(onResize).toHaveBeenLastCalledWith(264)
  })
})
