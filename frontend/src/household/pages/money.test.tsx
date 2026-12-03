import { describe, expect, it, vi, beforeEach } from 'vitest'
import { screen, within } from '@testing-library/react'
import { renderWithProviders } from '@/test/utils'
import '@/household/i18n'

const moneyApi = vi.hoisted(() => ({ state: vi.fn(), debts: vi.fn(), forecast: vi.fn() }))
const setupApi = vi.hoisted(() => ({ settings: vi.fn(), saveSettings: vi.fn(), participants: vi.fn(),
  addParticipant: vi.fn() }))

vi.mock('@/household/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/household/api')>()),
  money: moneyApi,
  setup: setupApi,
}))
vi.mock('@/contexts/workspace-context', () => ({
  useWorkspace: () => ({ canWrite: true, canManage: true, enabledModules: ['household'], isLoading: false }),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import MoneyPage from './money'
import SettingsPage from './settings'

beforeEach(() => {
  Object.values(moneyApi).forEach((fn) => fn.mockReset())
  Object.values(setupApi).forEach((fn) => fn.mockReset())
  moneyApi.state.mockResolvedValue({
    actual_cash_pence: 500000, card_liability_pence: {}, reserved_pence: 260000, total_backing_pence: 30000,
    total_available_pence: 20000, total_committed_pence: 10000, unallocated_pence: 210000,
    pots: [{ id: 'pot', name: 'Car maintenance', available_pence: 20000, backing_pence: 30000, committed_pence: 10000 }],
    findings: [],
  })
  moneyApi.debts.mockResolvedValue([{ id: 'd1', name: 'Card A', kind: 'card',
    method_label: 'Estimate: daily, 365 days, at statement', buckets: [],
    statements: [{ statement_date: '2025-01-29', label: 'Charged', balance_pence: 71337, interest_charged_pence: 1337,
      minimum_due_pence: 2037 }] }])
  moneyApi.forecast.mockResolvedValue({ label: 'Estimate: daily, 365 days, at statement', estimate: true,
    cycles: [{ statement_date: '2025-03-01', opening_pence: 71337, interest_pence: 1300, payment_pence: 10000,
      closing_pence: 62637, label: 'Estimate: daily, 365 days, at statement' }],
    total_interest_pence: 5400, cleared_on: '2025-09-01', warnings: [], charged: [] })
  setupApi.settings.mockResolvedValue({ exists: true, enabled: true, default_method: 'A', default_method_params: {},
    approver_policy: 'managers', personal_in_basis: false, match_tolerance_days: 3, match_tolerance_pence: 0,
    row_version: 4 })
  setupApi.participants.mockResolvedValue([{ id: 'a', name: 'A', user_id: null, archived_at: null }])
  setupApi.saveSettings.mockResolvedValue({})
})

describe('MoneyPage', () => {
  it('shows free cash with its breakdown, pots, and debts as charged beside estimate', async () => {
    renderWithProviders(<MoneyPage />)
    expect(await screen.findByText('Free to use')).toBeInTheDocument()
    expect(screen.getByText('£2,100.00')).toBeInTheDocument()
    expect(screen.getByText('Bills agreed but not paid yet')).toBeInTheDocument()
    expect(await screen.findByTestId('pot')).toHaveTextContent('Car maintenance')
    const debt = within(await screen.findByTestId('debt'))
    expect(debt.getByTestId('charged')).toHaveTextContent('Charged')
    expect(await debt.findByTestId('estimate')).toHaveTextContent('Estimate')
    expect(debt.getByTestId('estimate')).toHaveTextContent('daily, 365 days, at statement')
    expect(debt.getByText('Cleared by 2025-09-01 at the current payment.')).toBeInTheDocument()
  })
})

describe('SettingsPage', () => {
  it('saves the split and the approvers with the row version it read', async () => {
    const { user } = renderWithProviders(<SettingsPage />)
    await user.selectOptions(await screen.findByLabelText('Default split'), 'B')
    expect(setupApi.saveSettings).toHaveBeenCalledWith({ row_version: 4, default_method: 'B' })
    await user.selectOptions(screen.getByLabelText('Who approves the month'), 'all_contributors')
    expect(setupApi.saveSettings).toHaveBeenLastCalledWith({ row_version: 4, approver_policy: 'all_contributors' })
    expect(screen.getByText(/Everyone in this workspace sees/)).toBeInTheDocument()
  })
})
