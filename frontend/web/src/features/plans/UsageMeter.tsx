import type { Plan } from '../../lib/auth'
import { planLabel, usePlansDialog } from './plan'

/** The account row's plan line: plan name, today's questions against the daily quota, and a hairline bar. Opens
 * the plans page. */
export function UsageMeter({ plan }: { plan: Plan }) {
  const show = usePlansDialog((s) => s.show)
  const cap = typeof plan.limits.questions_per_day === 'number' ? plan.limits.questions_per_day : null
  const used = plan.usage.questions_day ?? 0
  const share = cap ? Math.min(1, used / cap) : 0
  const full = cap != null && used >= cap
  return (
    <button
      type="button"
      onClick={show}
      aria-label={`${planLabel(plan)}. ${cap == null ? '' : `${used} of ${cap} questions used today. `}See plans`}
      className="group mt-1 block w-full text-left"
      data-testid="plan"
    >
      <span className="flex items-baseline justify-between gap-2 text-[0.75rem]">
        <span className={`truncate ${plan.plan === 'pro' ? 'text-accent' : 'text-muted'} group-hover:underline`}>{planLabel(plan)}</span>
        {cap != null && (
          <span className={`shrink-0 tabular-nums ${full ? 'text-danger' : 'text-muted'}`}>
            {used}/{cap} today
          </span>
        )}
      </span>
      {cap != null && (
        <span aria-hidden className="mt-1 block h-[3px] overflow-hidden rounded-full bg-line">
          <span
            className={`block h-full rounded-full transition-[width] duration-500 ${full ? 'bg-danger' : 'bg-accent/80'}`}
            style={{ width: `${share * 100}%` }}
          />
        </span>
      )}
    </button>
  )
}
