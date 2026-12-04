/** Short relative time for lists ("just now", "5 min ago", "Yesterday", "Nov 12"), and a full local stamp. */
const MIN = 60_000
const HOUR = 60 * MIN
const DAY = 24 * HOUR

const dayMonth = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' })
const dayMonthYear = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
const full = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short', hour12: true })
const clock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', hour12: true }) // always 12-hour with AM/PM

/** Formats with the day period upper-cased ("pm" in some locales becomes "PM"). */
const upperPeriod = (f: Intl.DateTimeFormat, t: number) =>
  f.formatToParts(t).map((p) => (p.type === 'dayPeriod' ? p.value.toUpperCase() : p.value)).join('')

export function ago(iso: string, now = Date.now()): string {
  const t = new Date(iso).getTime()
  const d = now - t
  if (d < MIN) return 'just now'
  if (d < HOUR) return `${Math.floor(d / MIN)} min ago`
  const midnight = new Date(now).setHours(0, 0, 0, 0)
  if (t >= midnight) return `${Math.floor(d / HOUR)} h ago`
  if (t >= midnight - DAY) return 'Yesterday'
  return (new Date(t).getFullYear() === new Date(now).getFullYear() ? dayMonth : dayMonthYear).format(t)
}

export const stamp = (iso: string) => upperPeriod(full, new Date(iso).getTime())

/** A chat message's time in the reader's timezone: "Today, 11:05 PM", "Yesterday, 11:05 PM", "Nov 12, 11:05 PM". */
export function messageTime(iso: string, now = Date.now()): string {
  const t = new Date(iso).getTime()
  const midnight = new Date(now).setHours(0, 0, 0, 0)
  const day =
    t >= midnight ? 'Today'
    : t >= new Date(midnight).setDate(new Date(midnight).getDate() - 1) ? 'Yesterday'
    : (new Date(t).getFullYear() === new Date(now).getFullYear() ? dayMonth : dayMonthYear).format(t)
  return `${day}, ${upperPeriod(clock, t)}`
}

/** "Deletes in 3 days": an idle Free document inside its warning window (backend lifecycle/retention.py). */
export function deletesIn(iso: string, now = Date.now()): string {
  const days = Math.ceil((new Date(iso).getTime() - now) / 86_400_000)
  return days <= 0 ? 'Deletes today' : days === 1 ? 'Deletes tomorrow' : `Deletes in ${days} days`
}
