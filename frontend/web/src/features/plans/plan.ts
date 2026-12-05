import { useQuery } from '@tanstack/react-query'
import { create } from 'zustand'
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

/** "3 of 10 trial questions" or "3 of 15 questions today" for the account menu, or null when there is no cap. */
export function questionsLine(plan: Plan): string | null {
  const trial = plan.limits.trial_questions
  if (typeof trial === 'number') return `${plan.usage.trial_questions ?? 0} of ${trial} trial questions`
  const cap = plan.limits.questions_per_day
  if (typeof cap !== 'number') return null
  return `${plan.usage.questions_day ?? 0} of ${cap} questions today`
}

export type Limits = Record<string, number | boolean | string[] | null>
/** GET /api/plans: both plans for the plans page. */
export type PlansOut = { enabled: boolean; free: Limits; pro: Limits; pro_price_usd: number; trial_days: number }

export function usePlans(enabled = true) {
  return useQuery({
    queryKey: ['plans'],
    enabled,
    queryFn: async (): Promise<PlansOut> => (await fetch('/api/plans')).json() as Promise<PlansOut>,
    staleTime: 10 * 60_000,
  })
}

/** Whether the plans page is open; any locked choice or the account row opens it. */
export const usePlansDialog = create<{ open: boolean; show: () => void; hide: () => void }>((set) => ({
  open: false,
  show: () => set({ open: true }),
  hide: () => set({ open: false }),
}))

const num = (n: number) => n.toLocaleString('en-US')
const size = (mb: number) => (mb >= 1024 ? `${+(mb / 1024).toFixed(1)} GB` : `${num(mb)} MB`)

/** A plan's points for the plans page, most valuable first. `strong` is the number to stand out. */
export function planPoints(l: Limits): { strong?: string; text: string }[] {
  const n = (k: string) => (typeof l[k] === 'number' ? (l[k] as number) : null)
  const out: { strong?: string; text: string }[] = []
  const minutes = n('media_minutes_per_month')
  if (l.media) out.push(minutes == null ? { text: 'Audio and video, with timestamps' } : { strong: `${num(minutes / 60)} h`, text: 'of audio and video a month' })
  else if (n('taste_files')) out.push({ text: `Try audio or video once, up to ${n('taste_minutes')} minutes` })
  out.push(l.free_models_only ? { text: 'Fast models' } : { text: 'Every model, including the largest' })
  const large = n('large_questions_per_month')
  if (!l.free_models_only && large) out.push({ strong: num(large), text: 'large-model questions a month' })
  out.push(Array.isArray(l.thinking) ? { text: 'Light thinking' } : { text: 'Deep thinking, up to the highest level' })
  if (l.vision) out.push({ text: 'Reads pictures, scans and handwriting' })
  if (l.ask_selection) out.push({ text: 'Select any part of a page and ask about it' })
  out.push(l.share_document ? { text: 'Share links with the whole document, to view and download' } : { text: 'Share links with the cited sources' })
  const uploads = n('uploads_per_month')
  if (uploads != null) out.push({ strong: num(uploads), text: 'uploads a month' })
  const mb = n('max_file_mb')
  if (mb != null) out.push({ strong: size(mb), text: `files, up to ${num(n('max_pages') ?? 0)} pages` })
  const storage = n('storage_mb')
  if (storage != null) out.push({ strong: size(storage), text: 'storage' })
  const sessions = n('active_sessions')
  out.push(sessions == null ? { text: 'Unlimited conversations' } : { strong: num(sessions), text: 'conversations' })
  const web = n('web_searches_per_day')
  if (web != null) out.push({ strong: num(web), text: 'web searches a day' })
  return out
}
