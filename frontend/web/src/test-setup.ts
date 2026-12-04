import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { format } from 'node:util'
import { afterEach, beforeEach, vi } from 'vitest'

// React only logs invalid DOM nesting (a <button> inside a <button>, a <div> inside a <p>); fail the test instead.
const nesting = /cannot be a descendant of|cannot contain a nested|cannot be a child of/
let nestingErrors: string[] = []

beforeEach(() => {
  nestingErrors = []
  const original = console.error
  vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    const text = format(...args)
    if (nesting.test(text)) nestingErrors.push(text.split('\n')[0])
    original(...args)
  })
})

afterEach(() => {
  cleanup()
  vi.mocked(console.error).mockRestore?.()
  if (nestingErrors.length) throw new Error(`Invalid DOM nesting: ${[...new Set(nestingErrors)].join('; ')}`)
})
