/**
 * The unified Commitments page (proposal 2.4): household commitments, and
 * below them Securo's recurring bills not yet in the plan with "Add to plan".
 * With the module on, /recurring redirects here.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ChevronLeft, ChevronRight, Plus } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { extractApiError } from '@/lib/api-errors'
import { useWorkspace } from '@/contexts/workspace-context'
import { HOUSEHOLD_NS } from '@/household/i18n'
import {
  addMonths,
  formatPence,
  household,
  monthText,
  parsePence,
  type Commitment,
  type CommitmentStatus,
} from '@/household/api'

const STATUS_KEY: Record<CommitmentStatus, string> = {
  active: 'commitments.statusActive',
  paused: 'commitments.statusPaused',
  ended: 'commitments.statusEnded',
  not_started: 'commitments.statusNotStarted',
}

type DialogState =
  | { kind: 'none' }
  | { kind: 'edit'; commitment: Commitment }
  | { kind: 'create' }

export default function CommitmentsPage() {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const { canWrite } = useWorkspace()
  const queryClient = useQueryClient()
  const [month, setMonth] = useState(() => monthText(new Date()))
  const [dialog, setDialog] = useState<DialogState>({ kind: 'none' })
  const nextMonth = addMonths(month, 1)

  const commitments = useQuery({
    queryKey: ['household', 'commitments', month],
    queryFn: () => household.commitments(month),
  })
  const candidates = useQuery({
    queryKey: ['household', 'commitments', 'candidates'],
    queryFn: () => household.candidates(),
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['household'] })
  const onError = (error: unknown) => toast.error(extractApiError(error))

  const adopt = useMutation({
    mutationFn: (id: string) => household.adopt(id),
    onSuccess: () => { toast.success(t('commitments.saved')); refresh() },
    onError,
  })
  const version = useMutation({
    mutationFn: (args: { id: string; kind: 'change' | 'pause' | 'resume' | 'cancel'; amount_pence?: number;
      effective_month: string }) =>
      household.addVersion(args.id, { kind: args.kind, effective_month: args.effective_month,
        ...(args.amount_pence ? { amount_pence: args.amount_pence } : {}) }),
    onSuccess: () => { toast.success(t('commitments.saved')); setDialog({ kind: 'none' }); refresh() },
    onError,
  })
  const release = useMutation({
    mutationFn: (c: Commitment) => household.release(c.id, c.row_version),
    onSuccess: () => { toast.success(t('commitments.saved')); refresh() },
    onError,
  })
  const create = useMutation({
    mutationFn: household.create,
    onSuccess: () => { toast.success(t('commitments.saved')); setDialog({ kind: 'none' }); refresh() },
    onError,
  })

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">{t('commitments.title')}</h1>
          <p className="text-sm text-muted-foreground">{t('commitments.subtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="icon" aria-label={t('commitments.previousMonth')}
            onClick={() => setMonth(addMonths(month, -1))}><ChevronLeft size={16} /></Button>
          <span className="min-w-24 text-center font-medium" aria-label={t('commitments.month')}>{month}</span>
          <Button variant="outline" size="icon" aria-label={t('commitments.nextMonth')}
            onClick={() => setMonth(addMonths(month, 1))}><ChevronRight size={16} /></Button>
          {canWrite && (
            <Button onClick={() => setDialog({ kind: 'create' })}><Plus size={16} />{t('commitments.add')}</Button>
          )}
        </div>
      </div>

      {commitments.isError && <p className="text-destructive">{t('commitments.loadFailed')}</p>}
      {commitments.data && commitments.data.length === 0 && (
        <p className="text-muted-foreground">{t('commitments.empty')}</p>
      )}
      {commitments.data && commitments.data.length > 0 && (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="p-3">{t('commitments.name')}</th>
                <th className="p-3">{t('commitments.amount')}</th>
                <th className="p-3">{t('commitments.due')}</th>
                <th className="p-3">{t('commitments.status')}</th>
                {canWrite && <th className="p-3">{t('commitments.actions')}</th>}
              </tr>
            </thead>
            <tbody>
              {commitments.data.map((c) => (
                <tr key={c.id} className="border-t" data-testid="commitment-row">
                  <td className="p-3">
                    <div className="font-medium">{c.name}</div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      <Badge variant="secondary">{t(`commitments.kind_${c.kind}`)}</Badge>
                      <Badge variant="outline">
                        {c.source === 'securo_recurring' ? t('commitments.fromSecuro') : t('commitments.householdOnly')}
                      </Badge>
                      {c.current?.source === 'securo_edit' && (
                        <Badge variant="outline">{t('commitments.changedInSecuro')}</Badge>
                      )}
                      {c.month.overridden && <Badge variant="outline">{t('commitments.overridden')}</Badge>}
                    </div>
                  </td>
                  <td className="p-3 tabular-nums">{formatPence(c.month.amount_pence)}</td>
                  <td className="p-3">{c.month.due_dates.join(', ')}</td>
                  <td className="p-3">{t(STATUS_KEY[c.month.status])}</td>
                  {canWrite && (
                    <td className="p-3">
                      <div className="flex flex-wrap gap-1">
                        <Button size="sm" variant="outline" disabled={c.month.status === 'ended'}
                          onClick={() => setDialog({ kind: 'edit', commitment: c })}>{t('commitments.edit')}</Button>
                        {c.month.status === 'active' && (
                          <Button size="sm" variant="outline"
                            onClick={() => version.mutate({ id: c.id, kind: 'pause', effective_month: nextMonth })}>
                            {t('commitments.pause')}</Button>
                        )}
                        {c.month.status === 'paused' && (
                          <Button size="sm" variant="outline"
                            onClick={() => version.mutate({ id: c.id, kind: 'resume', effective_month: nextMonth })}>
                            {t('commitments.resume')}</Button>
                        )}
                        {c.month.status !== 'ended' && (
                          <Button size="sm" variant="outline"
                            onClick={() => version.mutate({ id: c.id, kind: 'cancel', effective_month: nextMonth })}>
                            {t('commitments.cancel')}</Button>
                        )}
                        <Button size="sm" variant="ghost" onClick={() => release.mutate(c)}>
                          {t('commitments.release')}</Button>
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <section className="space-y-2">
        <h2 className="text-lg font-semibold">{t('commitments.candidatesTitle')}</h2>
        {candidates.data && candidates.data.length === 0 && (
          <p className="text-muted-foreground">{t('commitments.candidatesEmpty')}</p>
        )}
        <ul className="divide-y rounded-lg border">
          {candidates.data?.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-3 p-3" data-testid="candidate-row">
              <div>
                <div className="font-medium">{r.description}</div>
                <div className="text-xs text-muted-foreground">{r.amount} {r.currency} · {r.frequency}</div>
              </div>
              {canWrite && (
                <Button size="sm" onClick={() => adopt.mutate(r.id)} disabled={adopt.isPending}>
                  {t('commitments.addToPlan')}
                </Button>
              )}
            </li>
          ))}
        </ul>
      </section>

      <AmountDialog
        key={dialog.kind === 'edit' ? dialog.commitment.id : dialog.kind}
        open={dialog.kind !== 'none'}
        title={dialog.kind === 'edit' ? `${t('commitments.edit')}: ${dialog.commitment.name}` : t('commitments.add')}
        withName={dialog.kind === 'create'}
        defaultMonth={dialog.kind === 'edit' ? month : nextMonth}
        pending={version.isPending || create.isPending}
        onClose={() => setDialog({ kind: 'none' })}
        onSave={({ name, pence, fromMonth, dueDay }) => {
          if (dialog.kind === 'edit') {
            version.mutate({ id: dialog.commitment.id, kind: 'change', amount_pence: pence, effective_month: fromMonth })
          } else if (dialog.kind === 'create') {
            create.mutate({ name: name ?? '', start_month: fromMonth, amount_pence: pence,
              ...(dueDay ? { due_day: dueDay } : {}) })
          }
        }}
      />
    </div>
  )
}

function AmountDialog(props: {
  open: boolean
  title: string
  withName: boolean
  defaultMonth: string
  pending: boolean
  onClose: () => void
  onSave: (values: { name?: string; pence: number; fromMonth: string; dueDay?: number }) => void
}) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const [name, setName] = useState('')
  const [amount, setAmount] = useState('')
  const [fromMonth, setFromMonth] = useState(props.defaultMonth)
  const [dueDay, setDueDay] = useState('')
  const pence = parsePence(amount)
  const day = dueDay ? Number(dueDay) : undefined
  const valid = pence !== null && pence > 0 && /^\d{4}-\d{2}$/.test(fromMonth) && (!props.withName || name.trim())
    && (day === undefined || (day >= 1 && day <= 31))
  return (
    <Dialog open={props.open} onOpenChange={(open) => { if (!open) props.onClose() }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{props.title}</DialogTitle></DialogHeader>
        <div className="space-y-3">
          {props.withName && (
            <div className="space-y-1">
              <Label htmlFor="hh-name">{t('commitments.name')}</Label>
              <Input id="hh-name" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
          )}
          <div className="space-y-1">
            <Label htmlFor="hh-amount">{t('commitments.amountLabel')}</Label>
            <Input id="hh-amount" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="hh-month">{props.withName ? t('commitments.startMonthLabel') : t('commitments.fromMonthLabel')}</Label>
            <Input id="hh-month" type="month" value={fromMonth} onChange={(e) => setFromMonth(e.target.value)} />
          </div>
          {props.withName && (
            <div className="space-y-1">
              <Label htmlFor="hh-due">{t('commitments.dueDayLabel')}</Label>
              <Input id="hh-due" inputMode="numeric" value={dueDay} onChange={(e) => setDueDay(e.target.value)} />
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={props.onClose}>{t('commitments.close')}</Button>
          <Button disabled={!valid || props.pending}
            onClick={() => valid && props.onSave({ name: name.trim() || undefined, pence: pence!, fromMonth, dueDay: day })}>
            {t('commitments.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
