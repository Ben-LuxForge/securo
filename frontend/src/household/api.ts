/**
 * Household API client. Uses Securo's own axios instance (auth and the
 * X-Workspace-Id header come with it), so lib/api.ts needs no edit.
 * Every write sends a fresh Idempotency-Key: a double click or a retry
 * cannot do the same thing twice.
 */
import api from '@/lib/api'

export type CommitmentStatus = 'active' | 'paused' | 'ended' | 'not_started'

export interface CommitmentVersion {
  id: string
  effective_from: string
  until: string | null
  revision: number
  kind: 'start' | 'change' | 'pause' | 'resume' | 'cancel'
  source: 'household' | 'adoption' | 'securo_edit' | 'release'
  amount_pence: number
  frequency: string
  due_day: number | null
  in_timeline: boolean
}

export interface Commitment {
  id: string
  name: string
  kind: 'bill' | 'allocation' | 'debt_payment'
  source: 'securo_recurring' | 'household'
  recurring_transaction_id: string | null
  archived_at: string | null
  row_version: number
  month: {
    month: string
    status: CommitmentStatus
    amount_pence: number
    due_dates: string[]
    overridden: boolean
  }
  current: CommitmentVersion | null
  versions: CommitmentVersion[]
}

export interface Candidate {
  id: string
  description: string
  amount: string
  currency: string
  frequency: string
  day_of_month: number | null
  next_occurrence: string
}

const key = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`

const write = { headers: () => ({ 'Idempotency-Key': key() }) }

export const household = {
  commitments: (month: string) =>
    api.get<Commitment[]>('/household/commitments', { params: { month } }).then((r) => r.data),
  candidates: () => api.get<Candidate[]>('/household/commitments/candidates').then((r) => r.data),
  adopt: (recurringTransactionId: string) =>
    api
      .post<Commitment>('/household/commitments/adopt', { recurring_transaction_id: recurringTransactionId },
        { headers: write.headers() })
      .then((r) => r.data),
  create: (body: { name: string; start_month: string; amount_pence: number; due_day?: number }) =>
    api.post<Commitment>('/household/commitments', body, { headers: write.headers() }).then((r) => r.data),
  addVersion: (
    id: string,
    body: { kind: 'change' | 'pause' | 'resume' | 'cancel'; effective_month: string; amount_pence?: number },
  ) =>
    api.post<Commitment>(`/household/commitments/${id}/versions`, body, { headers: write.headers() })
      .then((r) => r.data),
  release: (id: string, rowVersion: number) =>
    api.post<Commitment>(`/household/commitments/${id}/release`, { row_version: rowVersion },
      { headers: write.headers() }).then((r) => r.data),
}

/** Exact pounds-and-pence parsing: "12.5" -> 1250; anything else -> null. */
export function parsePence(text: string): number | null {
  const match = /^\s*(\d+)(?:\.(\d{1,2}))?\s*$/.exec(text)
  if (!match) return null
  return Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0'))
}

export function formatPence(pence: number): string {
  return new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(pence / 100)
}

export function monthText(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
}

export function addMonths(month: string, n: number): string {
  const [y, m] = month.split('-').map(Number)
  return monthText(new Date(y, m - 1 + n, 1))
}

// --- Wave 8: the month, money, debts and settings ------------------------------------

export type PlanStatus = 'draft' | 'approved' | 'revised' | 'closed'

export interface PlanLine {
  participant_id: string
  basis_pence: number | null
  responsibility_pence: number
  direct_pence: number
  transferred_pence: number
  pool_paid_personal_pence: number
  carry_forward_in_pence: number
  remaining_pence: number
  carry_forward_out_pence: number | null
}

export interface PlanPerson {
  id: string
  name: string | null
  current: PlanLine
  agreed: PlanLine | null
  actual: { transferred: number; pool_paid_personal: number; reimbursed: number }
  outstanding: { transfer_pence: number; reimbursement_pence: number; remaining_pence: number }
  variance: { responsibility_pence: number; direct_pence: number; transferred_pence: number } | null
}

export interface PlanException {
  code: string
  severity: 'blocks' | 'warning' | 'info'
  message: string
  person: string | null
  amount: number | null
  acceptable: boolean
  accepted: boolean
  needs_decision: boolean
}

export interface CalculationLine {
  kind: 'commitment' | 'pot_allocation'
  id: string
  name: string
  amount_pence: number
  funding: string
  paid_directly_by: string | null
}

export interface Calculation {
  month: string
  policy: { method: string; source: 'household' | 'month'; shares: Record<string, number>;
    fixed: Record<string, number>; personal_in_basis: boolean }
  inputs: {
    household_requirement_pence: number
    lines: CalculationLine[]
    funds_pence: number
    unallocated_pence: number | null
    people: Array<{ id: string; name: string | null; basis_pence: number | null; excluded_pence: number;
      personal_pence: number; direct_pence: number; payroll_pence: number; transferred_pence: number;
      pool_paid_personal_pence: number; carry_forward_pence: number }>
    payroll_variances: Array<{ source_id: string; participant_id: string; variance_pence: number }>
  }
  result: {
    method: string
    funds_used: number
    target: number
    pool_requirement: number
    difference: number
    checks: Record<string, boolean>
    blocked: boolean
    people: Array<{ id: string; name: string | null; responsibility: number; remaining: number; transfer: number;
      reimbursement: number; household_disposable: number; total_disposable: number; cash_available: number }>
  }
}

export interface Settlement {
  id: string
  kind: 'transfer' | 'pool_paid_personal' | 'commitment' | 'reimbursement'
  transaction_id: string
  participant_id: string | null
  commitment_id: string | null
  amount_pence: number
  reverses_settlement_id: string | null
  note: string | null
  created_at: string | null
}

export interface Plan {
  month: string
  status: PlanStatus
  period: { id: string; status: PlanStatus; row_version: number } | null
  changed_since_agreed: boolean
  revisions: Array<{ id: string; revision: number; kind: 'agreed' | 'revised' | 'closing'; reason: string | null;
    created_at: string | null }>
  people: PlanPerson[]
  bills: Array<{ id: string; name: string; due_pence: number; paid_pence: number; outstanding_pence: number }>
  settlements: Settlement[]
  calculation: Calculation
  inputs_hash?: string
  exceptions?: PlanException[]
  approvals?: string[]
  integrity?: Array<{ code: string; severity: 'blocks' | 'warning'; message: string }>
}

export interface IncomeSource {
  id: string
  participant_id: string
  name: string
  included: boolean
  month: { month: string; expected_net_pence: number | null; actual_net_pence: number | null;
    expected_deductions_pence: number; actual_deducted_pence: number | null; payroll_variance_pence: number | null }
}

export interface MoneyState {
  actual_cash_pence: number
  card_liability_pence: Record<string, number>
  reserved_pence: number
  total_backing_pence: number
  total_available_pence: number
  total_committed_pence: number
  unallocated_pence: number
  pots: Array<{ id: string; name: string | null; available_pence: number; backing_pence: number;
    committed_pence: number }>
  findings: string[]
}

export interface Debt {
  id: string
  name: string
  kind: 'card' | 'loan'
  method_label: string | null
  buckets: Array<{ id: string; kind: string; opening_pence: number; opened_on: string }>
  statements: Array<{ statement_date: string; label: string; balance_pence: number;
    interest_charged_pence: number | null; minimum_due_pence: number | null }>
}

export interface DebtForecast {
  label: string
  estimate: true
  cycles: Array<{ statement_date: string; opening_pence: number; interest_pence: number; payment_pence: number;
    closing_pence: number; label: string }>
  total_interest_pence: number
  cleared_on: string | null
  warnings: string[]
  charged: Debt['statements']
}

export interface Participant { id: string; name: string; user_id: string | null; archived_at: string | null }

export interface HouseholdSettings {
  exists: boolean
  enabled: boolean
  default_method: 'A' | 'B' | 'C' | 'D' | 'E'
  default_method_params: Record<string, unknown>
  approver_policy: 'managers' | 'all_contributors'
  personal_in_basis: boolean
  match_tolerance_days: number
  match_tolerance_pence: number
  row_version: number
}

export interface RecentTransaction { id: string; description: string; amount: number; date: string;
  type: 'debit' | 'credit' }

const post = <T>(url: string, body: unknown) =>
  api.post<T>(url, body, { headers: write.headers() }).then((r) => r.data)

export const plan = {
  get: (month: string, fundsPence?: number) =>
    api.get<Plan>(`/household/plan/${month}`, { params: fundsPence ? { funds_pence: fundsPence } : {} })
      .then((r) => r.data),
  open: (month: string) =>
    api.put(`/household/periods/${month}`, undefined, { headers: write.headers() }).then((r) => r.data),
  approve: (month: string, inputsHash: string, fundsPence = 0) =>
    post<Plan>(`/household/plan/${month}/approve`, { inputs_hash: inputsHash, funds_pence: fundsPence }),
  revise: (month: string, reason: string) => post<Plan>(`/household/plan/${month}/revise`, { reason }),
  close: (month: string) => post<Plan>(`/household/plan/${month}/close`, {}),
  decide: (month: string, body: { inputs_hash: string; code: string; participant_id?: string | null;
    decision: 'accept' | 'defer' | 'adjust' }) => post(`/household/plan/${month}/decisions`, body),
  settle: (month: string, body: { transaction_id: string; kind: Settlement['kind']; participant_id?: string;
    commitment_id?: string; amount_pence: number }) => post<Settlement>(`/household/plan/${month}/settlements`, body),
  undo: (settlementId: string) => post<Settlement>(`/household/settlements/${settlementId}/reverse`, {}),
}

export const money = {
  state: () => api.get<MoneyState>('/household/money').then((r) => r.data),
  income: (month: string) => api.get<IncomeSource[]>('/household/income', { params: { month } }).then((r) => r.data),
  recordActual: (sourceId: string, body: { month: string; amount_pence: number; deducted_pence?: number }) =>
    post(`/household/income/${sourceId}/actuals`, body),
  debts: () => api.get<Debt[]>('/household/debts').then((r) => r.data),
  forecast: (debtId: string) =>
    api.get<DebtForecast>(`/household/debts/${debtId}/forecast`, { params: { months: 120 } }).then((r) => r.data),
  /** Recent transactions to link a transfer or bill payment to (Securo's own list). */
  recent: (from: string, to: string) =>
    api.get<{ items: RecentTransaction[] }>('/transactions', { params: { from, to, limit: 50 } })
      .then((r) => r.data.items ?? []),
}

export const setup = {
  settings: () => api.get<HouseholdSettings>('/household/settings').then((r) => r.data),
  saveSettings: (body: Partial<HouseholdSettings> & { row_version: number }) =>
    api.put<HouseholdSettings>('/household/settings', body, { headers: write.headers() }).then((r) => r.data),
  participants: () => api.get<Participant[]>('/household/participants').then((r) => r.data),
  addParticipant: (name: string) => post<Participant>('/household/participants', { name }),
}

/** "Everything adds up": every engine check passed. */
export function addsUp(calc: Calculation): boolean {
  return Object.values(calc.result.checks).every(Boolean)
}
