import { describe, expect, it } from 'vitest'
import { ago, deletesIn, messageTime, stamp } from './time'

describe('ago', () => {
  const now = new Date(2026, 10, 28, 15, 0, 0).getTime()
  const at = (...a: [number, number, number, number?, number?]) => new Date(...(a as [number, number, number, number, number])).toISOString()

  it('reads like a list timestamp', () => {
    expect(ago(new Date(now - 20_000).toISOString(), now)).toBe('just now')
    expect(ago(new Date(now - 5 * 60_000).toISOString(), now)).toBe('5 min ago')
    expect(ago(at(2026, 10, 28, 9, 30), now)).toBe('5 h ago')
    expect(ago(at(2026, 10, 27, 23, 0), now)).toBe('Yesterday')
    expect(ago(at(2026, 10, 12, 10, 0), now)).toMatch(/12/)
    expect(ago(at(2025, 10, 12, 10, 0), now)).toMatch(/2025/)
  })
})

describe('messageTime', () => {
  const now = new Date(2026, 10, 28, 15, 0, 0).getTime()
  const at = (y: number, m: number, d: number, h: number, min: number) => new Date(y, m, d, h, min).toISOString()

  it('names the day, then the local clock time', () => {
    expect(messageTime(at(2026, 10, 28, 9, 30), now)).toMatch(/^Today, 9:30\s?AM$/)
    expect(messageTime(at(2026, 10, 27, 23, 5), now)).toMatch(/^Yesterday, 11:05\s?PM$/)
    expect(messageTime(at(2026, 10, 12, 10, 0), now)).toMatch(/12.*, .*10:00/)
    expect(messageTime(at(2025, 10, 12, 10, 0), now)).toMatch(/2025/)
  })

  it('keeps the full stamp on a 12-hour clock with upper-case AM/PM', () => {
    expect(stamp(new Date(2026, 10, 27, 23, 5).toISOString())).toMatch(/11:05\s?PM$/)
  })
})

describe('deletesIn', () => {
  const now = new Date(2026, 11, 4, 12, 0, 0).getTime()
  const plus = (days: number) => new Date(now + days * 86_400_000).toISOString()

  it('counts whole days left, rounding up', () => {
    expect(deletesIn(plus(13.2), now)).toBe('Deletes in 14 days')
    expect(deletesIn(plus(1), now)).toBe('Deletes tomorrow')
    expect(deletesIn(plus(-0.5), now)).toBe('Deletes today')
  })
})
