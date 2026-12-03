/**
 * The household settings tab: who contributes, the default split, who
 * approves a month, and the personal-commitments setting (G3, G4, G6).
 * Changes take effect from the next draft month; each one is audited.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { extractApiError } from '@/lib/api-errors'
import { useWorkspace } from '@/contexts/workspace-context'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { setup, type HouseholdSettings } from '@/household/api'

const METHODS: HouseholdSettings['default_method'][] = ['A', 'B', 'C', 'D', 'E']

export default function SettingsPage() {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const { canManage, canWrite } = useWorkspace()
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ['household', 'settings'], queryFn: setup.settings })
  const people = useQuery({ queryKey: ['household', 'participants'], queryFn: setup.participants })
  const [name, setName] = useState('')
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['household'] })
  const onError = (error: unknown) => toast.error(extractApiError(error))
  const save = useMutation({
    mutationFn: (change: Partial<HouseholdSettings>) =>
      setup.saveSettings({ row_version: settings.data?.row_version ?? 0, ...change }),
    onSuccess: () => { toast.success(t('settings.saved')); refresh() },
    onError,
  })
  const add = useMutation({
    mutationFn: () => setup.addParticipant(name.trim()),
    onSuccess: () => { setName(''); toast.success(t('settings.saved')); refresh() },
    onError,
  })
  const s = settings.data
  return (
    <div className="max-w-xl space-y-5">
      <h1 className="text-xl font-semibold">{t('settings.title')}</h1>
      <section className="space-y-2" aria-label={t('settings.people')}>
        <h2 className="font-medium">{t('settings.people')}</h2>
        <ul className="text-sm">
          {(people.data ?? []).filter((p) => !p.archived_at).map((p) => <li key={p.id}>{p.name}</li>)}
        </ul>
        {canWrite && (
          <div className="flex items-end gap-2">
            <div className="grow">
              <Label htmlFor="person">{t('settings.addPerson')}</Label>
              <Input id="person" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <Button size="sm" disabled={!name.trim() || add.isPending} onClick={() => add.mutate()}>{t('settings.add')}</Button>
          </div>
        )}
      </section>
      {s && (
        <section className="space-y-3 text-sm">
          <div>
            <Label htmlFor="method">{t('settings.split')}</Label>
            <select id="method" className="h-9 w-full rounded-md border bg-background px-2" value={s.default_method}
              disabled={!canManage} onChange={(e) => save.mutate({ default_method: e.target.value as HouseholdSettings['default_method'] })}>
              {METHODS.map((m) => <option key={m} value={m}>{t(`month.method_${m}`)}</option>)}
            </select>
          </div>
          <div>
            <Label htmlFor="approvers">{t('settings.approvers')}</Label>
            <select id="approvers" className="h-9 w-full rounded-md border bg-background px-2" value={s.approver_policy}
              disabled={!canManage}
              onChange={(e) => save.mutate({ approver_policy: e.target.value as HouseholdSettings['approver_policy'] })}>
              <option value="managers">{t('settings.approversManagers')}</option>
              <option value="all_contributors">{t('settings.approversEveryone')}</option>
            </select>
          </div>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={s.personal_in_basis} disabled={!canManage}
              onChange={(e) => save.mutate({ personal_in_basis: e.target.checked })} />
            {t('settings.personalInBasis')}
          </label>
          <p className="text-muted-foreground">{t('settings.privacy')}</p>
        </section>
      )}
    </div>
  )
}
