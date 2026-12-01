import { Link, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { CalendarClock } from 'lucide-react'
import { cn } from '@/lib/utils'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { useHouseholdOn } from '@/household/module'

/** The household links in Securo's sidebar (one slot in app-layout). Renders
 *  nothing unless the workspace has the module on. */
export function HouseholdNav({ collapsed, onNavigate }: { collapsed: boolean; onNavigate: () => void }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const location = useLocation()
  const { on, loading } = useHouseholdOn()
  if (loading || !on) return null
  const path = '/household/commitments'
  const active = location.pathname.startsWith(path)
  return (
    <Link
      to={path}
      onClick={onNavigate}
      title={t('nav.commitments')}
      aria-label={t('nav.commitments')}
      data-testid="nav-household-commitments"
      className={cn(
        'flex items-center gap-3 text-[13px] font-medium transition-all rounded-lg px-3 py-2',
        active
          ? 'bg-primary/[0.08] text-primary border-s-[3px] border-primary ps-[9px]'
          : 'text-sidebar-muted hover:bg-sidebar-accent hover:text-sidebar-foreground',
        collapsed && 'lg:h-10 lg:w-10 lg:justify-center lg:border-s-0 lg:px-0 lg:ps-0',
      )}
    >
      <CalendarClock size={17} className={cn('shrink-0', active ? 'text-primary' : 'text-sidebar-muted')} />
      <span className={cn(collapsed && 'lg:hidden')}>{t('nav.commitments')}</span>
    </Link>
  )
}
