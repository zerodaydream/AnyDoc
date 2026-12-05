import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ModelInfo } from '../../lib/api'
import type { Me, Plan } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { ModelControls } from '../chat/ModelControls'
import { PlansDialog } from './PlansDialog'
import { UsageMeter } from './UsageMeter'
import { planLabel, planPoints, questionsLine, usePlansDialog, type PlansOut } from './plan'

const free: Plan = {
  plan: 'free',
  status: 'free',
  period_end: null,
  limits: { questions_per_day: 15, thinking: ['off', 'minimal', 'low'] },
  usage: { questions_day: 3 },
  models: ['fast'],
}
const me = (plan: Plan): Me => ({ email: 'a@b.co', username: null, workspace_id: 'w', provider: 'supabase', plan })
const model = (id: string): ModelInfo => ({
  id,
  provider: 'gemini',
  name: id,
  input_token_limit: 131_072,
  output_token_limit: 8_192,
  thinking: true,
  available: true,
  thinking_levels: ['low', 'high'],
  default_thinking: 'high',
})

function renderPicker(plan: Plan) {
  useAccount.setState({ me: me(plan) })
  const models = { models: [model('big'), model('fast')], default_model: 'big', thinking_levels: ['low', 'high'], default_thinking: 'high', max_question_chars: 4000 }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url.includes('/api/me') ? me(plan) : models), { headers: { 'Content-Type': 'application/json' } })))
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ModelControls />
    </QueryClientProvider>,
  )
}

describe('plan labels', () => {
  it('names the plan and the trial days left', () => {
    expect(planLabel(free)).toBe('Free')
    const now = Date.parse('2026-12-02T00:00:00Z')
    expect(planLabel({ ...free, plan: 'pro', status: 'trialing', period_end: '2026-12-14T00:00:00Z' }, now)).toBe('Pro trial · 12 days left')
    expect(planLabel({ ...free, plan: 'pro', status: 'active' })).toBe('Pro')
    expect(questionsLine(free)).toBe('3 of 15 questions today')
    expect(questionsLine({ ...free, limits: {} })).toBeNull()
    expect(questionsLine({ ...free, limits: { trial_questions: 10, questions_per_day: 100 }, usage: { trial_questions: 4 } })).toBe(
      '4 of 10 trial questions',
    )
  })
})

describe('the picker on Free', () => {
  beforeEach(() => useUi.setState({ model: null, thinking: null }))
  afterEach(() => {
    useAccount.setState({ me: null })
    usePlansDialog.setState({ open: false })
  })

  it('starts on an allowed model and level, and marks the rest Pro', async () => {
    renderPicker(free)
    const modelBtn = await screen.findByRole('button', { name: 'Model' })
    expect(modelBtn).toHaveTextContent('fast') // the server default "big" needs Pro
    expect(screen.getByRole('button', { name: 'Thinking' })).toHaveTextContent('low') // "high" lowered
    await userEvent.click(modelBtn)
    const big = within(screen.getByRole('menu')).getByRole('menuitemradio', { name: /big/ })
    expect(within(big).getByText('Pro')).toBeInTheDocument()
    await userEvent.click(big) // a locked model opens the plans page instead of switching
    expect(usePlansDialog.getState().open).toBe(true)
    expect(useUi.getState().model).toBeNull()
  })

  it('opens everything on Pro', async () => {
    renderPicker({ ...free, plan: 'pro', status: 'active', limits: {}, models: null })
    expect(await screen.findByRole('button', { name: 'Model' })).toHaveTextContent('big')
    expect(screen.getByRole('button', { name: 'Thinking' })).toHaveTextContent('high')
  })
})

const plansBody: PlansOut = {
  enabled: true,
  pro_price_usd: 70,
  trial_days: 14,
  free: { questions_per_day: 15, questions_per_month: null, media: false, taste_files: 1, taste_minutes: 10, free_models_only: true, thinking: ['off', 'low'], uploads_per_month: 5, max_file_mb: 20, max_pages: 100, storage_mb: 500, active_sessions: 5, web_searches_per_day: 5, vision: false },
  pro: { questions_per_day: 100, questions_per_month: 2000, media: true, media_minutes_per_month: 600, free_models_only: false, large_questions_per_month: 150, thinking: null, uploads_per_month: 300, max_file_mb: 100, max_pages: 500, storage_mb: 20480, active_sessions: null, web_searches_per_day: 200, vision: true },
}

describe('the plans page', () => {
  afterEach(() => {
    useAccount.setState({ me: null })
    usePlansDialog.setState({ open: false })
  })

  it('shows Free and Pro with the daily question quota first and the yearly price', async () => {
    useAccount.setState({ me: me(free) })
    usePlansDialog.setState({ open: true })
    vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url.includes('/api/plans') ? plansBody : me(free)), { headers: { 'Content-Type': 'application/json' } })))
    render(
      <QueryClientProvider client={new QueryClient()}>
        <PlansDialog />
      </QueryClientProvider>,
    )
    const pro = await screen.findByRole('region', { name: 'Pro plan' })
    expect(within(screen.getByTestId('pro-quota')).getByText('100')).toBeInTheDocument()
    expect(within(screen.getByTestId('pro-quota')).getByText('Up to 2,000 a month')).toBeInTheDocument()
    expect(within(screen.getByTestId('free-quota')).getByText('15')).toBeInTheDocument()
    expect(within(pro).getByText('$70')).toBeInTheDocument()
    expect(within(pro).getByText('About $5.83 a month, billed yearly')).toBeInTheDocument()
    expect(within(pro).getByRole('button', { name: 'Upgrade to Pro' })).toBeDisabled() // billing isn't live yet
    const freeCard = screen.getByRole('region', { name: 'Free plan' })
    expect(within(freeCard).getByText('$0')).toBeInTheDocument()
    expect(within(freeCard).getAllByText('Free')).toHaveLength(1) // the name only, never repeated as the price
    expect(within(freeCard).getByText('Your plan')).toBeInTheDocument()
  })

  it('lists the most valuable points with their numbers', () => {
    const pro = planPoints(plansBody.pro)
    expect(pro[0]).toEqual({ strong: '10 h', text: 'of audio and video a month' })
    expect(pro.map((p) => p.text)).toContain('Unlimited conversations')
    expect(planPoints(plansBody.free)[0].text).toBe('Try audio or video once, up to 10 minutes')
    expect(planPoints({ ...plansBody.pro, share_document: true }).map((p) => p.text)).toContain('Share links with the whole document, to view and download')
    expect(planPoints({ ...plansBody.free, share_document: false }).map((p) => p.text)).toContain('Share links with the cited sources')
  })
})

describe('the usage meter', () => {
  it('shows today against the daily quota and opens the plans page', async () => {
    const pro: Plan = { ...free, plan: 'pro', status: 'active', limits: { questions_per_day: 100 }, usage: { questions_day: 100 } }
    render(<UsageMeter plan={pro} />)
    const meter = screen.getByTestId('plan')
    expect(meter).toHaveTextContent('Pro')
    expect(meter).toHaveTextContent('100/100 today')
    expect(within(meter).getByText('100/100 today')).toHaveClass('text-danger') // at the limit
    await userEvent.click(meter)
    expect(usePlansDialog.getState().open).toBe(true)
    usePlansDialog.setState({ open: false })
  })

  it('a trial counts its total questions, not today\'s', () => {
    const trial: Plan = {
      plan: 'pro',
      status: 'trialing',
      period_end: new Date(Date.now() + 5 * 86_400_000).toISOString(),
      limits: { questions_per_day: 100, trial_questions: 10 },
      usage: { questions_day: 2, trial_questions: 4 },
      models: null,
    }
    render(<UsageMeter plan={trial} />)
    const meter = screen.getByTestId('plan')
    expect(meter).toHaveTextContent('4/10 questions')
    expect(meter).not.toHaveTextContent('today')
    expect(meter).toHaveAccessibleName(/4 of 10 questions used in your trial/)
  })
})
