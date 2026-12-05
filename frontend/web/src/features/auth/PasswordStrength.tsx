import { Check } from 'lucide-react'
import { LEVELS, passwordRules, strength } from './passwordRules'

const tick = 'flex items-center gap-1.5 transition-colors duration-300'

/** Full-width bar that grows and shifts from red to green as the password gets stronger; the rules sit below in a
 * 2×2 grid with the level on the right. */
export function PasswordStrength({ password }: { password: string }) {
  const level = strength(password)
  const pct = password ? ((level + 1) / LEVELS.length) * 100 : 0
  const color = `color-mix(in oklch, var(--danger), var(--success) ${(level / (LEVELS.length - 1)) * 100}%)`
  return (
    <div className="space-y-2 pt-1">
      <div
        className="h-1 w-full overflow-hidden rounded-full bg-line"
        role="meter"
        aria-label="Password strength"
        aria-valuemin={0}
        aria-valuemax={LEVELS.length - 1}
        aria-valuenow={level}
        aria-valuetext={password ? LEVELS[level] : 'Empty'}
      >
        <div
          className="h-full rounded-full transition-[width,background-color] duration-500 ease-out motion-reduce:transition-none"
          style={{ width: `${pct}%`, backgroundColor: color }}
        />
      </div>
      <div className="flex items-start justify-between gap-3 text-[0.75rem]">
        <ul className="grid grid-flow-col grid-rows-2 gap-x-5 gap-y-1">
          {passwordRules(password).map((r) => (
            <li key={r.label} className={`${tick} ${r.ok ? 'text-success' : 'text-muted'}`}>
              <Check size={12} strokeWidth={2.5} className={`transition-opacity duration-300 ${r.ok ? 'opacity-100' : 'opacity-40'}`} aria-hidden />
              {r.label}
            </li>
          ))}
        </ul>
        <span className="font-medium whitespace-nowrap transition-colors duration-500" style={{ color }} aria-hidden>
          {password ? LEVELS[level] : ''}
        </span>
      </div>
    </div>
  )
}

/** Under the confirmation field: a tick once it matches, nothing before the user types. */
export function ConfirmMatch({ password, confirm }: { password: string; confirm: string }) {
  if (!confirm) return null
  const ok = confirm === password
  return (
    <p className={`${tick} pt-0.5 text-[0.75rem] ${ok ? 'text-success' : 'text-muted'}`}>
      {ok && <Check size={12} strokeWidth={2.5} aria-hidden />}
      {ok ? 'Passwords match' : 'Doesn’t match yet'}
    </p>
  )
}
