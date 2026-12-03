import { Check } from 'lucide-react'
import { Dialog } from '../../components/ui/Dialog'
import type { Plan } from '../../lib/auth'
import { planPoints, usePlan, usePlans, usePlansDialog, type Limits } from './plan'

/** Free and Pro side by side. The daily question quota leads each card; Pro's points carry the clay accent. */
export function PlansDialog() {
  const { open, hide } = usePlansDialog()
  const plans = usePlans(open).data
  const plan = usePlan()
  if (!open || !plans?.enabled) return null
  const monthly = (plans.pro_price_usd / 12).toFixed(2)
  return (
    <Dialog title="Plans" onClose={hide} wide>
      <p className="mb-3 text-[0.8125rem] text-muted">Every answer is cited and checked against your file, on every plan.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Card name="Free" limits={plans.free} current={plan?.plan === 'free'}>
          <Price amount="$0" note="No card needed" />
        </Card>
        <Card name="Pro" limits={plans.pro} current={plan?.plan === 'pro'} pro plan={plan}>
          <Price amount={`$${plans.pro_price_usd}`} per="/ year" note={`About $${monthly} a month, billed yearly`} />
        </Card>
      </div>
      <p className="mt-3 text-[0.75rem] leading-5 text-muted">
        Daily limits reset at 00:00 UTC, monthly ones on the 1st.
        {plans.trial_days > 0 && ` New accounts get Pro free for ${plans.trial_days} days.`} If Pro ends, your files stay
        readable.
      </p>
    </Dialog>
  )
}

function Card({
  name,
  limits,
  current,
  pro = false,
  plan,
  children,
}: {
  name: string
  limits: Limits
  current: boolean
  pro?: boolean
  plan?: Plan | null
  children: React.ReactNode
}) {
  const perDay = typeof limits.questions_per_day === 'number' ? limits.questions_per_day : null
  const perMonth = typeof limits.questions_per_month === 'number' ? limits.questions_per_month : null
  return (
    <section
      aria-label={`${name} plan`}
      className={`relative flex flex-col overflow-hidden rounded-xl border p-4 ${pro ? 'border-accent/35 bg-surface/60' : 'border-line'}`}
    >
      {pro && <div aria-hidden className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent/70 to-transparent" />}
      <div className="flex h-7 items-center justify-between gap-2">
        <h3 className="font-serif text-[1.1875rem] leading-7 text-fg">{name}</h3>
        {current && <span className="rounded-full border border-line px-2 py-px text-[0.6875rem] text-muted">{yourPlan(plan)}</span>}
      </div>
      {children}

      <div className="mt-3 border-y border-line/70 py-2.5" data-testid={`${name.toLowerCase()}-quota`}>
        <div className="flex items-baseline gap-2">
          <span className={`font-serif text-[2rem] leading-none tabular-nums ${pro ? 'text-accent' : 'text-fg'}`}>{perDay ?? '∞'}</span>
          <span className="text-[0.8125rem] text-fg">questions a day</span>
        </div>
        <p className="mt-1 text-[0.75rem] text-muted">{perMonth ? `Up to ${perMonth.toLocaleString('en-US')} a month` : 'Resets every day'}</p>
      </div>

      <ul className="mt-3 flex-1 space-y-1.5">
        {planPoints(limits).map((p) => (
          <li key={p.text} className="flex items-start gap-2 text-[0.8125rem] leading-5">
            <Check size={14} aria-hidden className={`mt-0.5 shrink-0 ${pro ? 'text-accent' : 'text-muted'}`} />
            <span className="text-fg/90">
              {p.strong && <span className="font-medium text-fg tabular-nums">{p.strong} </span>}
              {p.text}
            </span>
          </li>
        ))}
      </ul>

      {pro && !current && (
        <div className="mt-3">
          <button
            disabled
            className="w-full rounded-lg bg-accent px-3 py-2 text-[0.8125rem] font-medium text-on-accent disabled:cursor-not-allowed disabled:opacity-60"
          >
            Upgrade to Pro
          </button>
          <p className="mt-1.5 text-center text-[0.6875rem] text-muted">Checkout opens soon</p>
        </div>
      )}
    </section>
  )
}

function Price({ amount, per, note }: { amount: string; per?: string; note: string }) {
  return (
    <div className="mt-1.5">
      <span className="font-serif text-[1.625rem] leading-none text-fg">{amount}</span>
      {per && <span className="ml-1 text-[0.8125rem] text-muted">{per}</span>}
      <p className="mt-1 text-[0.75rem] text-muted">{note}</p>
    </div>
  )
}

/** The tag on the current plan's card: never repeats the card's name. */
function yourPlan(plan?: Plan | null): string {
  if (plan?.status !== 'trialing' || !plan.period_end) return 'Your plan'
  const days = Math.max(0, Math.ceil((Date.parse(plan.period_end) - Date.now()) / 86_400_000))
  return `Trial · ${days} day${days === 1 ? '' : 's'} left`
}
