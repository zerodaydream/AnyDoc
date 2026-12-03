import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FileIcon } from './FileIcon'

const badge = (el: HTMLElement) => el.querySelector('text')!.textContent
const color = (el: HTMLElement) => el.querySelector('rect')!.getAttribute('fill')

describe('FileIcon', () => {
  it('labels every EveryDoc format with its own badge', () => {
    const got = ['pdf', 'text', 'markdown', 'docx', 'csv', 'xlsx', 'json', 'jsonl', 'xml', 'pptx'].map((f) => {
      const { container } = render(<FileIcon format={f} />)
      return badge(container)
    })
    expect(got).toEqual(['PDF', 'TXT', 'MD', 'DOC', 'CSV', 'XLS', 'JSON', 'JSONL', 'XML', 'PPT'])
  })

  it('shows an image\'s own kind on the badge', () => {
    expect(badge(render(<FileIcon format="image" filename="IMG_0042.HEIC" />).container)).toBe('HEIC')
    expect(badge(render(<FileIcon format="image" filename="scan.jpeg" />).container)).toBe('JPG')
    expect(badge(render(<FileIcon format="image" />).container)).toBe('IMG')
    expect(color(render(<FileIcon filename="receipt.png" />).container)).toBe('#1D7F86')
  })

  it('falls back to the file name, then to the extension, then to FILE', () => {
    expect(badge(render(<FileIcon filename="Q3 Review.PPTX" />).container)).toBe('PPT')
    expect(badge(render(<FileIcon filename="photo.webp" />).container)).toBe('WEBP')
    expect(badge(render(<FileIcon filename="notes.backup" />).container)).toBe('FILE')
    expect(badge(render(<FileIcon />).container)).toBe('FILE')
    // The validated format wins over a misleading name.
    expect(color(render(<FileIcon format="pdf" filename="x.csv" />).container)).toBe('#C8473B')
  })

  it('is decorative beside a written name and labelled on its own', () => {
    const plain = render(<FileIcon format="pdf" />).container.querySelector('svg')!
    expect(plain).toHaveAttribute('aria-hidden', 'true')
    const named = render(<FileIcon format="pdf" label="attention-paper" />).container.querySelector('svg')!
    expect(named).toHaveAttribute('role', 'img')
    expect(named).toHaveAttribute('aria-label', 'attention-paper')
  })

  it('keeps the page 4:5 at any size', () => {
    const svg = render(<FileIcon format="pdf" size={30} />).container.querySelector('svg')!
    expect([svg.getAttribute('width'), svg.getAttribute('height')]).toEqual(['24', '30'])
  })
})
