/**
 * One card per person at the top of the month (proposal 11.2): what to
 * transfer, what has already counted, the responsibility and what remains.
 * Every figure opens to show how it was worked out; nothing hides behind a
 * dialog.
 */
import { useTranslation } from 'react-i18next'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { formatPence, type PlanPerson } from '@/household/api'
import { Figure } from '@/household/components/figure'

export function PersonCard({ person }: { person: PlanPerson }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const line = person.current
  const out = person.outstanding
  const paidBack = out.reimbursement_pence > 0
  const contributed = line.direct_pence + person.actual.transferred
  return (
    <article className="rounded-lg border bg-card p-3" data-testid="person-card" aria-label={person.name ?? ''}>
      <h3 className="mb-1 font-semibold">{person.name}</h3>
      <div className="divide-y text-sm">
        <Figure
          testId="figure-transfer"
          label={paidBack ? t('month.paidBackToYou') : t('month.transferThisMonth')}
          value={formatPence(paidBack ? out.reimbursement_pence : out.transfer_pence)}
          strong
          rows={[
            [t('month.responsibility'), formatPence(line.responsibility_pence)],
            [t('month.alreadyPaidDirect'), `− ${formatPence(line.direct_pence)}`],
            [t('month.alreadyTransferred'), `− ${formatPence(person.actual.transferred)}`],
            [t('month.poolPaidForYou'), `+ ${formatPence(person.actual.pool_paid_personal)}`],
            [t('month.carriedForward'), formatPence(line.carry_forward_in_pence)],
            [t('month.paidBack'), `+ ${formatPence(person.actual.reimbursed)}`],
          ]}
        />
        <Figure
          testId="figure-contributed"
          label={t('month.alreadyContributed')}
          value={formatPence(contributed)}
          rows={[
            [t('month.alreadyPaidDirect'), formatPence(line.direct_pence)],
            [t('month.alreadyTransferred'), formatPence(person.actual.transferred)],
          ]}
        />
        <Figure
          testId="figure-responsibility"
          label={t('month.responsibility')}
          value={formatPence(line.responsibility_pence)}
          rows={[
            [t('month.income'), line.basis_pence === null ? t('month.none') : formatPence(line.basis_pence)],
            ...(person.agreed
              ? [[t('month.agreed'), formatPence(person.agreed.responsibility_pence)] as [string, string]]
              : []),
            ...(person.variance && person.variance.responsibility_pence !== 0
              ? [[t('month.changedSinceAgreed'), formatPence(person.variance.responsibility_pence)] as [string, string]]
              : []),
          ]}
        />
        <Figure
          testId="figure-remaining"
          label={t('month.stillToPay')}
          value={formatPence(out.remaining_pence)}
          rows={[
            [t('month.planned'), formatPence(line.remaining_pence)],
            [t('month.alreadyTransferred'), formatPence(person.actual.transferred)],
          ]}
        />
      </div>
    </article>
  )
}
