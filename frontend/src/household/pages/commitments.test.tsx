import { describe, expect, it, vi, beforeEach } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import { renderWithProviders } from '@/test/utils'
import '@/household/i18n'
import type { Commitment } from '@/household/api'

const api = vi.hoisted(() => ({
  commitments: vi.fn(),
  candidates: vi.fn(),
  adopt: vi.fn(),
  create: vi.fn(),
  addVersion: vi.fn(),
  release: vi.fn(),
}))

vi.mock('@/household/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/household/api')>()),
  household: api,
}))
vi.mock('@/contexts/workspace-context', () => ({
  useWorkspace: () => ({ canWrite: true, enabledModules: ['household'], isLoading: false }),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import CommitmentsPage from './commitments'

const rent: Commitment = {
  id: 'c1', name: 'Rent', kind: 'bill', source: 'securo_recurring', recurring_transaction_id: 'r1',
  archived_at: null, row_version: 1,
  month: { month: '2026-12', status: 'active', amount_pence: 100000, due_dates: ['2026-12-01'], overridden: false },
  current: { id: 'v2', effective_from: '2026-12', until: null, revision: 1, kind: 'change', source: 'securo_edit',
    amount_pence: 100000, frequency: 'monthly', due_day: 1, in_timeline: true },
  versions: [],
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset())
  api.commitments.mockResolvedValue([rent])
  api.candidates.mockResolvedValue([
    { id: 'r9', description: 'Council tax', amount: '150.00', currency: 'GBP', frequency: 'monthly',
      day_of_month: 5, next_occurrence: '2026-12-05' },
  ])
  api.adopt.mockResolvedValue(rent)
})

describe('CommitmentsPage', () => {
  it('lists commitments with their month amount and the bills not yet in the plan', async () => {
    renderWithProviders(<CommitmentsPage />)
    expect(await screen.findByText('Rent')).toBeInTheDocument()
    expect(screen.getByText('£1,000.00')).toBeInTheDocument()
    expect(screen.getByText('Changed on the recurring page')).toBeInTheDocument()
    expect(await screen.findByText('Council tax')).toBeInTheDocument()
  })

  it('adds a recurring bill to the plan', async () => {
    const { user } = renderWithProviders(<CommitmentsPage />)
    await user.click(await screen.findByRole('button', { name: 'Add to plan' }))
    await waitFor(() => expect(api.adopt).toHaveBeenCalledWith('r9'))
  })

  it('pauses from next month', async () => {
    api.addVersion.mockResolvedValue(rent)
    const { user } = renderWithProviders(<CommitmentsPage />)
    await user.click(await screen.findByRole('button', { name: 'Pause from next month' }))
    await waitFor(() => expect(api.addVersion).toHaveBeenCalled())
    const [id, body] = api.addVersion.mock.calls[0]
    expect(id).toBe('c1')
    expect(body.kind).toBe('pause')
    expect(body.effective_month).toMatch(/^\d{4}-\d{2}$/)
  })
})
