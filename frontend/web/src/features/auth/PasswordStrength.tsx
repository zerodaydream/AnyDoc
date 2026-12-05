import { Check } from 'lucide-react'
import { LEVELS, passwordRules, strength } from './passwordRules'

/** Bar that grows and shifts from red to green as the password gets stronger, with the rules as ticks below. */
export function PasswordStrength({ password }: { password: string }) {
  const level = strength(password)
  const pct = password ? ((level + 1) / LEVELS.length) * 100 : 0
  const color = `color-mix(in oklch, var(--danger), var(--success) ${(level / (LEVELS.length - 1)) * 100}%)`
  return (
    <div className="space-y-2 pt-0.5">
      <div className="flex items-center gap-3">
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-line" role="meter" aria-label="Password strength"
          aria-valuemin={0} aria-valuemax={LEVELS.length - 1} aria-valuenow={level} aria-valuetext={password ? LEVELS[level] : 'Empty'}>
          <div
            className="h-full rounded-full transition-[width,background-color] duration-500 ease-out motion-reduce:transition-none"
            style={{ width: `${pct}%`, backgroundColor: color }}
          />
        </div>
        <span className="w-[5.5rem] text-right text-[0.75rem] font-medium transition-colors duration-500" style={{ color: password ? color : undefined }}>
          {password ? LEVELS[level] : ''}
        </span>
      </div>
      <ul className="flex flex-wrap gap-x-3 gap-y-1 text-[0.75rem]">
        {passwordRules(password).map((r) => (
          <li key={r.label} className={`flex items-center gap-1 transition-colors duration-300 ${r.ok ? 'text-success' : 'text-muted'}`}>
            <Check size={12} strokeWidth={2.5} className={`transition-opacity duration-300 ${r.ok ? 'opacity-100' : 'opacity-30'}`} aria-hidden />
            {r.label}
          </li>
        ))}
      </ul>
    </div>
  )
}
