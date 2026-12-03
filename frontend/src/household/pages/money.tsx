/**
 * The household's money: cash, what is set aside in pots, what is reserved
 * for approved bills, what is free (section 5.1), and each card or loan with
 * its forecast. A forecast is always labelled as an estimate with its method;
 * what the lender charged is labelled "Charged" and kept apart (7.5).
 */
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Badge } from '@/components/ui/badge'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { Figure } from '@/household/components/figure'
import { formatPence, money, type Debt } from '@/household/api'

export default function MoneyPage() {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const state = useQuery({ queryKey: ['household', 'money'], queryFn: money.state })
  const debts = useQuery({ queryKey: ['household', 'debts'], queryFn: money.debts })
  const s = state.data
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">{t('money.title')}</h1>
      {s && (
        <section className="rounded-lg border p-3 text-sm" aria-label={t('money.cash')}>
          <Figure testId="figure-unallocated" label={t('money.free')} value={formatPence(s.unallocated_pence)} strong
            rows={[
              [t('money.cash'), formatPence(s.actual_cash_pence)],
              [t('money.inPots'), `− ${formatPence(s.total_backing_pence)}`],
              [t('money.reserved'), `− ${formatPence(s.reserved_pence)}`],
            ]} />
          {s.findings.length > 0 && (
            <ul className="mt-2 text-destructive">
              {s.findings.map((f) => <li key={f}>{t(`money.finding_${f.split(':')[0]}`, { defaultValue: f })}</li>)}
            </ul>
          )}
        </section>
      )}
      {s && s.pots.length > 0 && (
        <section className="space-y-2" aria-label={t('money.pots')}>
          <h2 className="font-medium">{t('money.pots')}</h2>
          <div className="grid gap-2 sm:grid-cols-2">
            {s.pots.map((pot) => (
              <div key={pot.id} className="rounded-lg border p-3 text-sm" data-testid="pot">
                <Figure label={pot.name ?? ''} value={formatPence(pot.available_pence)}
                  rows={[
                    [t('money.setAside'), formatPence(pot.backing_pence)],
                    [t('money.onCards'), formatPence(pot.committed_pence)],
                    [t('money.available'), formatPence(pot.available_pence)],
                  ]} />
              </div>
            ))}
          </div>
        </section>
      )}
      <section className="space-y-2" aria-label={t('money.debts')}>
        <h2 className="font-medium">{t('money.debts')}</h2>
        {debts.data?.length === 0 && <p className="text-sm text-muted-foreground">{t('money.noDebts')}</p>}
        <div className="grid gap-2 sm:grid-cols-2">
          {(debts.data ?? []).map((d) => <DebtCard key={d.id} debt={d} />)}
        </div>
      </section>
    </div>
  )
}

function DebtCard({ debt }: { debt: Debt }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const forecast = useQuery({ queryKey: ['household', 'debt-forecast', debt.id], queryFn: () => money.forecast(debt.id) })
  const f = forecast.data
  const last = debt.statements[debt.statements.length - 1]
  return (
    <article className="space-y-1 rounded-lg border p-3 text-sm" data-testid="debt">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">{debt.name}</h3>
        <Badge variant="outline">{t(`money.kind_${debt.kind}`)}</Badge>
      </div>
      {last && (
        <p data-testid="charged">
          <Badge variant="secondary">{t('money.charged')}</Badge>{' '}
          {t('money.lastStatement', { date: last.statement_date, balance: formatPence(last.balance_pence) })}
          {last.interest_charged_pence !== null && <> · {t('money.interest')} {formatPence(last.interest_charged_pence)}</>}
        </p>
      )}
      {f && (
        <div data-testid="estimate">
          <Badge variant="outline">{t('money.estimate')}</Badge>{' '}
          <span className="text-muted-foreground">{f.label.replace(/^Estimate: /, '')}</span>
          <Figure label={t('money.interestUntilClear')} value={formatPence(f.total_interest_pence)}
            rows={f.cycles.slice(0, 12).map((c) => [c.statement_date, `${formatPence(c.interest_pence)} · ${formatPence(c.closing_pence)}`])} />
          <p>{f.cleared_on ? t('money.clearedBy', { date: f.cleared_on }) : t('money.notCleared')}</p>
          {f.warnings.map((w) => <p key={w} className="text-destructive">{t(`money.warning_${w}`)}</p>)}
        </div>
      )}
    </article>
  )
}
