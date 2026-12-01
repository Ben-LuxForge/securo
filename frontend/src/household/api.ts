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
