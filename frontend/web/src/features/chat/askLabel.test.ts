import { describe, expect, it } from 'vitest'
import { askPlaceholder } from './askLabel'

describe('composer placeholder', () => {
  it('names the file by its format', () => {
    expect(askPlaceholder('markdown', true)).toBe('Ask about your markdown')
    expect(askPlaceholder('video', true)).toBe('Ask about your video')
    expect(askPlaceholder('xlsx', true)).toBe('Ask about your spreadsheet')
    expect(askPlaceholder('audio', false)).toBe('Available once your recording is ready')
    expect(askPlaceholder(null, true)).toBe('Ask about your document') // unknown format
  })
})
