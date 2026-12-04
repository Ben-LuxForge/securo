/**
 * The month (proposal 11.1 and 11.2): person cards first, then the six steps
 * with a step bar. Every figure opens to its breakdown. There is no
 * confirmation dialog anywhere: a decision is a button beside what it decides,
 * and a mistake is undone with Undo (8.3).
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { CheckCircle2, ChevronLeft, ChevronRight, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { extractApiError } from '@/lib/api-errors'
import { cn } from '@/lib/utils'
import { useWorkspace } from '@/contexts/workspace-context'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { Figure } from '@/household/components/figure'
import { PersonCard } from '@/household/components/person-card'
import {
  addMonths,
  addsUp,
  formatPence,
  money,
  monthText,
  parsePence,
  plan as planApi,
  type Plan,
  type Settlement,
} from '@/household/api'

const STEPS = ['open', 'wages', 'review', 'calculate', 'approve', 'record'] as const
type Step = (typeof STEPS)[number]

function firstStep(p: Plan | undefined): Step {
  if (!p || !p.period) return 'open'
  if (p.status === 'approved' || p.status === 'closed') return 'record'
  if (p.exceptions?.some((e) => e.needs_decision) || p.integrity?.some((f) => f.severity === 'blocks')) return 'review'
  return 'approve'
}

export default function MonthPage() {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const { canWrite } = useWorkspace()
  const queryClient = useQueryClient()
  const [month, setMonth] = useState(() => monthText(new Date()))
  const [chosen, setChosen] = useState<Step | null>(null)
  const [funds, setFunds] = useState(0)

  const planQuery = useQuery({ queryKey: ['household', 'plan', month, funds], queryFn: () => planApi.get(month, funds) })
  const p = planQuery.data
  const step: Step = chosen ?? firstStep(p)
  const editable = p?.status === 'draft' || p?.status === 'revised'

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['household'] })
  const onError = (error: unknown) => toast.error(extractApiError(error))
  const done = () => { toast.success(t('month.saved')); refresh() }

  const open = useMutation({ mutationFn: () => planApi.open(month), onSuccess: done, onError })
  const approve = useMutation({
    mutationFn: () => planApi.approve(month, p?.inputs_hash ?? '', funds),
    onSuccess: () => { done(); setChosen('record') },
    onError,
  })
  const accept = useMutation({
    mutationFn: (e: { code: string; person: string | null }) =>
      planApi.decide(month, { inputs_hash: p?.inputs_hash ?? '', code: e.code, participant_id: e.person,
        decision: 'accept' }),
    onSuccess: done,
    onError,
  })
  const close = useMutation({ mutationFn: () => planApi.close(month), onSuccess: done, onError })

  const switchMonth = (n: number) => { setMonth(addMonths(month, n)); setChosen(null); setFunds(0) }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h1 className="text-xl font-semibold">{t('month.title')}</h1>
          {p && <Badge variant={p.status === 'draft' ? 'outline' : 'secondary'}>{t(`month.status_${p.status}`)}</Badge>}
          {p?.changed_since_agreed && <Badge variant="outline">{t('month.changedSinceAgreed')}</Badge>}
        </div>
        <div className="flex items-center gap-1">
          <Button variant="outline" size="icon" aria-label={t('month.previousMonth')} onClick={() => switchMonth(-1)}>
            <ChevronLeft size={16} />
          </Button>
          <span className="min-w-20 text-center text-sm font-medium" data-testid="month">{month}</span>
          <Button variant="outline" size="icon" aria-label={t('month.nextMonth')} onClick={() => switchMonth(1)}>
            <ChevronRight size={16} />
          </Button>
        </div>
      </div>

      {planQuery.isError && <p className="text-destructive">{extractApiError(planQuery.error)}</p>}

      {p && (
        <>
          <section aria-label={t('month.people')} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {p.people.map((person) => <PersonCard key={person.id} person={person} />)}
          </section>

          <AddsUp plan={p} />

          <nav aria-label={t('month.steps')} className="flex gap-1 overflow-x-auto pb-1" data-testid="step-bar">
            {STEPS.map((s, i) => (
              <button
                key={s}
                type="button"
                onClick={() => setChosen(s)}
                aria-current={s === step ? 'step' : undefined}
                ref={s === step ? (el) => el?.scrollIntoView?.({ inline: 'center', block: 'nearest' }) : undefined}
                className={cn('whitespace-nowrap rounded-full border px-3 py-1 text-xs',
                  s === step ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground')}
              >
                {i + 1}. {t(`month.step_${s}`)}
              </button>
            ))}
          </nav>

          <section className="rounded-lg border p-3" data-testid={`step-${step}`}>
            {step === 'open' && (
              p.period
                ? <p className="text-sm">{t('month.isOpen')}</p>
                : canWrite && <Button onClick={() => open.mutate()} disabled={open.isPending}>{t('month.openMonth')}</Button>
            )}
            {step === 'wages' && <WagesStep month={month} canWrite={canWrite && editable} onSaved={done} onError={onError} />}
            {step === 'review' && (
              <div className="space-y-2">
                {(p.exceptions ?? []).filter((e) => e.severity !== 'info').length === 0 && (
                  <p className="text-sm">{t('month.nothingToDecide')}</p>
                )}
                {(p.exceptions ?? []).map((e) => (
                  <div key={`${e.code}-${e.person}`} data-testid="exception"
                    className={cn('flex flex-wrap items-center justify-between gap-2 rounded border p-2 text-sm',
                      e.severity === 'blocks' && !e.accepted && 'border-destructive/50 text-destructive')}>
                    <span>
                      {e.message}
                      {e.amount !== null && <> ({formatPence(Math.abs(e.amount))})</>}
                      {e.person && <> · {p.people.find((x) => x.id === e.person)?.name}</>}
                    </span>
                    {e.accepted && <Badge variant="secondary">{t('month.accepted')}</Badge>}
                    {e.needs_decision && e.acceptable && canWrite && (
                      <Button size="sm" variant="outline" onClick={() => accept.mutate(e)}>{t('month.accept')}</Button>
                    )}
                    {e.needs_decision && !e.acceptable && <span className="text-xs">{t('month.fixFirst')}</span>}
                  </div>
                ))}
                {(p.integrity ?? []).map((f, i) => (
                  <div key={`${f.code}-${i}`} data-testid="integrity"
                    className={cn('rounded border p-2 text-sm', f.severity === 'blocks' && 'border-destructive/50 text-destructive')}>
                    {f.message}
                  </div>
                ))}
                <Link to="/household/commitments" className="text-sm text-primary underline">{t('month.reviewCommitments')}</Link>
              </div>
            )}
            {step === 'calculate' && (
              <div className="space-y-3 text-sm">
                <p>{t('month.method', { method: t(`month.method_${p.calculation.policy.method}`) })}</p>
                <Figure
                  testId="figure-household-total"
                  label={t('month.householdNeeds')}
                  value={formatPence(p.calculation.inputs.household_requirement_pence)}
                  rows={p.calculation.inputs.lines.map((l) => [l.name, formatPence(l.amount_pence)])}
                />
                {editable && canWrite && (
                  <div className="flex items-end gap-2">
                    <div>
                      <Label htmlFor="funds">{t('month.useSavedCash')}</Label>
                      <Input id="funds" inputMode="decimal" className="w-32" defaultValue={funds ? String(funds / 100) : ''}
                        onBlur={(ev) => setFunds(parsePence(ev.target.value) ?? 0)} />
                    </div>
                  </div>
                )}
              </div>
            )}
            {step === 'approve' && (
              <div className="space-y-2 text-sm">
                {editable && canWrite && (
                  <Button onClick={() => approve.mutate()}
                    disabled={approve.isPending || !p.inputs_hash || (p.exceptions ?? []).some((e) => e.needs_decision)
                      || (p.integrity ?? []).some((f) => f.severity === 'blocks')}>
                    {t('month.approveMonth')}
                  </Button>
                )}
                {(p.exceptions ?? []).some((e) => e.needs_decision) && <p>{t('month.decideFirst')}</p>}
                {(p.status === 'approved' || p.status === 'closed') && <p>{t('month.approvedNote')}</p>}
                {p.status === 'approved' && canWrite && <ReviseForm month={month} onSaved={() => { done(); setChosen(null) }} onError={onError} />}
              </div>
            )}
            {step === 'record' && (
              <RecordStep plan={p} month={month} canWrite={canWrite} onSaved={done} onError={onError}
                onClose={() => close.mutate()} />
            )}
          </section>
        </>
      )}
    </div>
  )
}

function AddsUp({ plan }: { plan: Plan }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const ok = addsUp(plan.calculation)
  const failing = Object.entries(plan.calculation.result.checks).filter(([, v]) => !v).map(([k]) => k)
  return (
    <p className={cn('flex items-center gap-1 text-sm', ok ? 'text-emerald-600' : 'text-destructive')}
      data-testid="adds-up">
      {ok ? <CheckCircle2 size={16} aria-hidden /> : <XCircle size={16} aria-hidden />}
      {ok ? t('month.addsUp') : t('month.doesNotAddUp', { checks: failing.join(', ') })}
    </p>
  )
}

function WagesStep({ month, canWrite, onSaved, onError }: {
  month: string; canWrite: boolean; onSaved: () => void; onError: (e: unknown) => void
}) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const income = useQuery({ queryKey: ['household', 'income', month], queryFn: () => money.income(month) })
  const [values, setValues] = useState<Record<string, { net: string; deducted: string }>>({})
  const save = useMutation({
    mutationFn: (id: string) => {
      const v = values[id] ?? { net: '', deducted: '' }
      const net = parsePence(v.net)
      if (net === null) throw new Error(t('month.enterAmount'))
      const deducted = v.deducted ? parsePence(v.deducted) : null
      return money.recordActual(id, { month, amount_pence: net, ...(deducted !== null ? { deducted_pence: deducted } : {}) })
    },
    onSuccess: onSaved,
    onError,
  })
  if (!income.data) return null
  if (income.data.length === 0) return <p className="text-sm">{t('month.noIncome')}</p>
  return (
    <div className="space-y-3 text-sm">
      {income.data.map((s) => (
        <div key={s.id} className="space-y-1 rounded border p-2" data-testid="wage">
          <div className="flex justify-between gap-2">
            <span className="font-medium">{s.name}{!s.included && <> · {t('month.notShared')}</>}</span>
            <span className="tabular-nums">
              {s.month.actual_net_pence !== null
                ? `${t('month.arrived')} ${formatPence(s.month.actual_net_pence)}`
                : `${t('month.expected')} ${formatPence(s.month.expected_net_pence ?? 0)}`}
            </span>
          </div>
          {canWrite && (
            <div className="flex flex-wrap items-end gap-2">
              <div>
                <Label htmlFor={`net-${s.id}`}>{t('month.actualPay')}</Label>
                <Input id={`net-${s.id}`} inputMode="decimal" className="w-28"
                  onChange={(e) => setValues({ ...values, [s.id]: { ...(values[s.id] ?? { deducted: '' }), net: e.target.value } })} />
              </div>
              <div>
                <Label htmlFor={`ded-${s.id}`}>{t('month.payrollDeduction')}</Label>
                <Input id={`ded-${s.id}`} inputMode="decimal" className="w-28"
                  onChange={(e) => setValues({ ...values, [s.id]: { ...(values[s.id] ?? { net: '' }), deducted: e.target.value } })} />
              </div>
              <Button size="sm" onClick={() => save.mutate(s.id)}>{t('month.save')}</Button>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

const KINDS: Settlement['kind'][] = ['transfer', 'commitment', 'pool_paid_personal', 'reimbursement']

function RecordStep({ plan, month, canWrite, onSaved, onError, onClose }: {
  plan: Plan; month: string; canWrite: boolean; onSaved: () => void; onError: (e: unknown) => void; onClose: () => void
}) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const [kind, setKind] = useState<Settlement['kind']>('transfer')
  const [target, setTarget] = useState('')
  const [txn, setTxn] = useState('')
  const [amount, setAmount] = useState('')
  const recent = useQuery({
    queryKey: ['household', 'recent', month],
    queryFn: () => money.recent(`${month}-01`, `${addMonths(month, 1)}-01`),
    enabled: canWrite && plan.status !== 'closed',
  })
  const record = useMutation({
    mutationFn: () => {
      const pence = parsePence(amount)
      if (pence === null || !txn || !target) throw new Error(t('month.fillAll'))
      return planApi.settle(month, { transaction_id: txn, kind, amount_pence: pence,
        ...(kind === 'commitment' ? { commitment_id: target } : { participant_id: target }) })
    },
    onSuccess: () => { setAmount(''); setTxn(''); onSaved() },
    onError,
  })
  const undo = useMutation({ mutationFn: (id: string) => planApi.undo(id), onSuccess: onSaved, onError })
  const names = Object.fromEntries(plan.people.map((x) => [x.id, x.name ?? '']))
  const bills = Object.fromEntries(plan.bills.map((b) => [b.id, b.name]))
  const reversed = new Set(plan.settlements.map((s) => s.reverses_settlement_id).filter(Boolean))
  const targets = kind === 'commitment' ? plan.bills.map((b) => [b.id, b.name]) : plan.people.map((x) => [x.id, x.name ?? ''])
  return (
    <div className="space-y-3 text-sm">
      <div className="space-y-1">
        <h3 className="font-medium">{t('month.bills')}</h3>
        {plan.bills.map((b) => (
          <div key={b.id} className="flex justify-between gap-2" data-testid="bill">
            <span>{b.name}</span>
            <span className="tabular-nums">
              {b.outstanding_pence === 0 ? t('month.paid') : `${t('month.stillToPay')} ${formatPence(b.outstanding_pence)}`}
            </span>
          </div>
        ))}
      </div>
      {canWrite && plan.status !== 'closed' && (
        <div className="space-y-2 rounded border p-2" data-testid="record-form">
          <h3 className="font-medium">{t('month.recordPayment')}</h3>
          <div className="grid gap-2 sm:grid-cols-2">
            <div>
              <Label htmlFor="kind">{t('month.what')}</Label>
              <select id="kind" className="h-9 w-full rounded-md border bg-background px-2" value={kind}
                onChange={(e) => { setKind(e.target.value as Settlement['kind']); setTarget('') }}>
                {KINDS.map((k) => <option key={k} value={k}>{t(`month.kind_${k}`)}</option>)}
              </select>
            </div>
            <div>
              <Label htmlFor="target">{kind === 'commitment' ? t('month.bill') : t('month.person')}</Label>
              <select id="target" className="h-9 w-full rounded-md border bg-background px-2" value={target}
                onChange={(e) => setTarget(e.target.value)}>
                <option value="">—</option>
                {targets.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
            </div>
            <div>
              <Label htmlFor="txn">{t('month.transaction')}</Label>
              <select id="txn" className="h-9 w-full rounded-md border bg-background px-2" value={txn}
                onChange={(e) => {
                  setTxn(e.target.value)
                  const found = recent.data?.find((r) => r.id === e.target.value)
                  if (found && !amount) setAmount(String(Math.abs(found.amount)))
                }}>
                <option value="">—</option>
                {(recent.data ?? []).map((r) => (
                  <option key={r.id} value={r.id}>{r.date} · {r.description} · {formatPence(Math.round(Math.abs(r.amount) * 100))}</option>
                ))}
              </select>
            </div>
            <div>
              <Label htmlFor="amount">{t('month.amount')}</Label>
              <Input id="amount" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </div>
          </div>
          <Button size="sm" onClick={() => record.mutate()} disabled={record.isPending}>{t('month.record')}</Button>
        </div>
      )}
      {plan.settlements.length > 0 && (
        <div className="space-y-1">
          <h3 className="font-medium">{t('month.recorded')}</h3>
          {plan.settlements.map((s) => (
            <div key={s.id} className="flex items-center justify-between gap-2" data-testid="settlement">
              <span>
                {t(`month.kind_${s.kind}`)} · {s.commitment_id ? bills[s.commitment_id] : names[s.participant_id ?? '']}
                {s.reverses_settlement_id && <> · {t('month.undone')}</>}
              </span>
              <span className="flex items-center gap-2 tabular-nums">
                {formatPence(s.amount_pence)}
                {canWrite && !s.reverses_settlement_id && !reversed.has(s.id) && plan.status !== 'closed' && (
                  <Button size="sm" variant="ghost" onClick={() => undo.mutate(s.id)}>{t('month.undo')}</Button>
                )}
              </span>
            </div>
          ))}
        </div>
      )}
      {canWrite && plan.status === 'approved' && (
        <Button variant="outline" onClick={onClose}>{t('month.closeMonth')}</Button>
      )}
      {plan.status === 'closed' && <p>{t('month.closedNote')}</p>}
    </div>
  )
}

function ReviseForm({ month, onSaved, onError }: { month: string; onSaved: () => void; onError: (e: unknown) => void }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const [reason, setReason] = useState('')
  const revise = useMutation({ mutationFn: () => planApi.revise(month, reason), onSuccess: onSaved, onError })
  return (
    <div className="flex flex-wrap items-end gap-2" data-testid="revise-form">
      <div className="grow">
        <Label htmlFor="reason">{t('month.whyChange')}</Label>
        <Input id="reason" value={reason} onChange={(e) => setReason(e.target.value)} />
      </div>
      <Button variant="outline" size="sm" disabled={!reason.trim() || revise.isPending} onClick={() => revise.mutate()}>
        {t('month.changeMonth')}
      </Button>
    </div>
  )
}
