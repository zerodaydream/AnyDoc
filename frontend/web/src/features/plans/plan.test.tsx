import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ModelInfo } from '../../lib/api'
import type { Me, Plan } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { ModelControls } from '../chat/ModelControls'
import { planLabel, questionsLine } from './plan'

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
  })
})

describe('the picker on Free', () => {
  beforeEach(() => useUi.setState({ model: null, thinking: null }))
  afterEach(() => useAccount.setState({ me: null }))

  it('starts on an allowed model and level, and marks the rest Pro', async () => {
    renderPicker(free)
    const modelBtn = await screen.findByRole('button', { name: 'Model' })
    expect(modelBtn).toHaveTextContent('fast') // the server default "big" needs Pro
    expect(screen.getByRole('button', { name: 'Thinking' })).toHaveTextContent('low') // "high" lowered
    await userEvent.click(modelBtn)
    const big = within(screen.getByRole('menu')).getByRole('menuitemradio', { name: /big/ })
    expect(big).toBeDisabled()
    expect(within(big).getByText('Pro')).toBeInTheDocument()
  })

  it('opens everything on Pro', async () => {
    renderPicker({ ...free, plan: 'pro', status: 'active', limits: {}, models: null })
    expect(await screen.findByRole('button', { name: 'Model' })).toHaveTextContent('big')
    expect(screen.getByRole('button', { name: 'Thinking' })).toHaveTextContent('high')
  })
})
