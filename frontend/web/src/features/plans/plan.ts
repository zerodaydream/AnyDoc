import { useQuery } from '@tanstack/react-query'
import { authApi, type Plan } from '../../lib/auth'
import { useAccount } from '../../stores/account'

/** The signed-in account's plan, kept fresh for the usage meter (null in local mode). */
export function usePlan(): Plan | null {
  const me = useAccount((s) => s.me)
  const q = useQuery({ queryKey: ['me'], queryFn: authApi.me, enabled: !!me, initialData: me ?? undefined, staleTime: 30_000 })
  const plan = q.data?.plan ?? null
  return plan && plan.plan !== 'local' ? plan : null
}

export const modelAllowed = (plan: Plan | null, id: string) => !plan?.models || plan.models.includes(id)

export function levelAllowed(plan: Plan | null, level: string): boolean {
  const allowed = plan?.limits.thinking
  return !Array.isArray(allowed) || allowed.includes(level)
}

/** "Free", "Pro", or "Pro trial · 12 days left". */
export function planLabel(plan: Plan, now = Date.now()): string {
  if (plan.plan !== 'pro') return 'Free'
  if (plan.status !== 'trialing' || !plan.period_end) return 'Pro'
  const days = Math.max(0, Math.ceil((Date.parse(plan.period_end) - now) / 86_400_000))
  return `Pro trial · ${days} day${days === 1 ? '' : 's'} left`
}

/** "3 of 15 questions today" for the account menu, or null when the plan has no daily cap. */
export function questionsLine(plan: Plan): string | null {
  const cap = plan.limits.questions_per_day
  if (typeof cap !== 'number') return null
  return `${plan.usage.questions_day ?? 0} of ${cap} questions today`
}
