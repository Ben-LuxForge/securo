import { describe, expect, it, vi, beforeEach } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import { renderWithProviders } from '@/test/utils'
import '@/household/i18n'
import type { Plan } from '@/household/api'

const planApi = vi.hoisted(() => ({
  get: vi.fn(), open: vi.fn(), approve: vi.fn(), revise: vi.fn(), close: vi.fn(), decide: vi.fn(),
  settle: vi.fn(), undo: vi.fn(),
}))
const moneyApi = vi.hoisted(() => ({ income: vi.fn(), recordActual: vi.fn(), recent: vi.fn(), state: vi.fn(),
  debts: vi.fn(), forecast: vi.fn() }))

vi.mock('@/household/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/household/api')>()),
  plan: planApi,
  money: moneyApi,
}))
vi.mock('@/contexts/workspace-context', () => ({
  useWorkspace: () => ({ canWrite: true, canManage: true, enabledModules: ['household'], isLoading: false }),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import MonthPage from './month'

const line = (responsibility: number, direct: number, remaining: number) => ({
  participant_id: '', basis_pence: 300000, responsibility_pence: responsibility, direct_pence: direct,
  transferred_pence: 0, pool_paid_personal_pence: 0, carry_forward_in_pence: 0, remaining_pence: remaining,
  carry_forward_out_pence: null,
})

/** The proposal's V1 household (6.9), as the server answers for a draft month. */
function v1Plan(overrides: Partial<Plan> = {}): Plan {
  return {
    month: '2026-12', status: 'draft',
    period: { id: 'p1', status: 'draft', row_version: 1 },
    changed_since_agreed: false, revisions: [],
    people: [
      { id: 'a', name: 'A', current: { ...line(165000, 40000, 125000), participant_id: 'a' }, agreed: null,
        actual: { transferred: 0, pool_paid_personal: 0, reimbursed: 0 },
        outstanding: { transfer_pence: 125000, reimbursement_pence: 0, remaining_pence: 125000 }, variance: null },
      { id: 'b', name: 'B', current: { ...line(135000, 0, 135000), participant_id: 'b' }, agreed: null,
        actual: { transferred: 0, pool_paid_personal: 0, reimbursed: 0 },
        outstanding: { transfer_pence: 135000, reimbursement_pence: 0, remaining_pence: 135000 }, variance: null },
    ],
    bills: [{ id: 'rent', name: 'Rent', due_pence: 200000, paid_pence: 0, outstanding_pence: 200000 }],
    settlements: [],
    calculation: {
      month: '2026-12',
      policy: { method: 'A', source: 'household', shares: { a: 5500, b: 4500 }, fixed: {}, personal_in_basis: false },
      inputs: { household_requirement_pence: 300000, funds_pence: 0, unallocated_pence: 0, payroll_variances: [],
        people: [],
        lines: [
          { kind: 'commitment', id: 'rent', name: 'Rent', amount_pence: 200000, funding: 'pool', paid_directly_by: null },
          { kind: 'commitment', id: 'bills', name: 'Bills', amount_pence: 60000, funding: 'pool', paid_directly_by: null },
          { kind: 'commitment', id: 'car', name: 'Car', amount_pence: 40000, funding: 'direct', paid_directly_by: 'payroll' },
        ] },
      result: { method: 'A', funds_used: 0, target: 300000, pool_requirement: 260000, difference: 0, blocked: false,
        checks: { I1: true, I2: true, I3: true }, people: [] },
    },
    inputs_hash: 'h'.repeat(64),
    exceptions: [],
    approvals: [],
    ...overrides,
  }
}

beforeEach(() => {
  Object.values(planApi).forEach((fn) => fn.mockReset())
  Object.values(moneyApi).forEach((fn) => fn.mockReset())
  planApi.get.mockResolvedValue(v1Plan())
  moneyApi.income.mockResolvedValue([])
  moneyApi.recent.mockResolvedValue([
    { id: 't1', description: 'Transfer from B', amount: 1350, date: '2026-12-02', type: 'credit' },
  ])
})

describe('MonthPage', () => {
  it('shows a card per person with the 11.2 lines', async () => {
    renderWithProviders(<MonthPage />)
    const cards = await screen.findAllByTestId('person-card')
    expect(cards).toHaveLength(2)
    const a = within(cards[0])
    expect(a.getByTestId('figure-transfer')).toHaveTextContent('Transfer this month')
    expect(a.getByTestId('figure-transfer')).toHaveTextContent('£1,250.00')
    expect(a.getByTestId('figure-contributed')).toHaveTextContent('Already paid£400.00')
    expect(a.getByTestId('figure-responsibility')).toHaveTextContent('Share of the household')
    expect(a.getByTestId('figure-responsibility')).toHaveTextContent('£1,650.00')
    expect(a.getByTestId('figure-remaining')).toHaveTextContent('Still to pay£1,250.00')
    expect(screen.getByText('Everything adds up')).toBeInTheDocument()
  })

  it('every figure opens to its breakdown', async () => {
    const { user } = renderWithProviders(<MonthPage />)
    const card = within((await screen.findAllByTestId('person-card'))[0])
    await user.click(card.getByText('Transfer this month'))
    const breakdown = card.getAllByTestId('breakdown')[0]
    expect(within(breakdown).getByText('Paid directly')).toBeInTheDocument()
    expect(within(breakdown).getByText('− £400.00')).toBeInTheDocument()
  })

  it('approves the figures shown, without a dialog', async () => {
    planApi.approve.mockResolvedValue(v1Plan({ status: 'approved' }))
    const { user } = renderWithProviders(<MonthPage />)
    await user.click(await screen.findByRole('button', { name: 'Approve this month' }))
    await waitFor(() => expect(planApi.approve).toHaveBeenCalledWith(expect.any(String), 'h'.repeat(64), 0))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('asks for a decision before approval, and accepts in place', async () => {
    planApi.get.mockResolvedValue(v1Plan({ exceptions: [
      { code: 'HOUSEHOLD_SHORTFALL', severity: 'blocks', message: 'The fixed amounts are less than the household needs.',
        person: null, amount: 50000, acceptable: true, accepted: false, needs_decision: true },
    ] }))
    planApi.decide.mockResolvedValue({})
    const { user } = renderWithProviders(<MonthPage />)
    expect(await screen.findByTestId('step-review')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Accept' }))
    await waitFor(() => expect(planApi.decide).toHaveBeenCalled())
    expect(planApi.decide.mock.calls[0][1]).toMatchObject({ code: 'HOUSEHOLD_SHORTFALL', decision: 'accept',
      inputs_hash: 'h'.repeat(64) })
    await user.click(screen.getByRole('button', { name: /Approve$/ }))
    expect(screen.getByRole('button', { name: 'Approve this month' })).toBeDisabled()
  })

  it('records a transfer, offers Undo and closes an agreed month', async () => {
    const approved = v1Plan({ status: 'approved', period: { id: 'p1', status: 'approved', row_version: 2 },
      settlements: [{ id: 's1', kind: 'transfer', transaction_id: 't0', participant_id: 'a', commitment_id: null,
        amount_pence: 125000, reverses_settlement_id: null, note: null, created_at: null }] })
    planApi.get.mockResolvedValue(approved)
    planApi.settle.mockResolvedValue({})
    planApi.undo.mockResolvedValue({})
    planApi.close.mockResolvedValue(approved)
    const { user } = renderWithProviders(<MonthPage />)
    const form = within(await screen.findByTestId('record-form'))
    await user.selectOptions(form.getByLabelText('Person'), 'b')
    await waitFor(() => expect(form.getByRole('option', { name: /Transfer from B/ })).toBeInTheDocument())
    await user.selectOptions(form.getByLabelText('Transaction'), 't1')
    await user.click(form.getByRole('button', { name: 'Record' }))
    await waitFor(() => expect(planApi.settle).toHaveBeenCalledWith(expect.any(String), {
      transaction_id: 't1', kind: 'transfer', amount_pence: 135000, participant_id: 'b' }))
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(planApi.undo).toHaveBeenCalledWith('s1'))
    await user.click(screen.getByRole('button', { name: 'Close the month' }))
    await waitFor(() => expect(planApi.close).toHaveBeenCalled())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('opens a month that has not started', async () => {
    planApi.get.mockResolvedValue(v1Plan({ period: null }))
    planApi.open.mockResolvedValue({})
    const { user } = renderWithProviders(<MonthPage />)
    await user.click(await screen.findByRole('button', { name: 'Open this month' }))
    await waitFor(() => expect(planApi.open).toHaveBeenCalled())
  })
})
