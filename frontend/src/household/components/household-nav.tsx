import { Link, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { CalendarCheck, CalendarClock, Settings2, Wallet } from 'lucide-react'
import { cn } from '@/lib/utils'
import { HOUSEHOLD_NS } from '@/household/i18n'
import { useHouseholdOn } from '@/household/module'

const LINKS = [
  { path: '/household', exact: true, key: 'nav.month', icon: CalendarCheck, testId: 'nav-household-month' },
  { path: '/household/commitments', key: 'nav.commitments', icon: CalendarClock, testId: 'nav-household-commitments' },
  { path: '/household/money', key: 'nav.money', icon: Wallet, testId: 'nav-household-money' },
  { path: '/household/settings', key: 'nav.settings', icon: Settings2, testId: 'nav-household-settings' },
] as const

/** The household links in Securo's sidebar (one slot in app-layout). Renders
 *  nothing unless the workspace has the module on. */
export function HouseholdNav({ collapsed, onNavigate }: { collapsed: boolean; onNavigate: () => void }) {
  const { t } = useTranslation(HOUSEHOLD_NS)
  const location = useLocation()
  const { on, loading } = useHouseholdOn()
  if (loading || !on) return null
  return (
    <>
      {LINKS.map((link) => {
        const active = 'exact' in link ? location.pathname === link.path : location.pathname.startsWith(link.path)
        const Icon = link.icon
        return (
          <Link
            key={link.path}
            to={link.path}
            onClick={onNavigate}
            title={t(link.key)}
            aria-label={t(link.key)}
            data-testid={link.testId}
            className={cn(
              'flex items-center gap-3 text-[13px] font-medium transition-all rounded-lg px-3 py-2',
              active
                ? 'bg-primary/[0.08] text-primary border-s-[3px] border-primary ps-[9px]'
                : 'text-sidebar-muted hover:bg-sidebar-accent hover:text-sidebar-foreground',
              collapsed && 'lg:h-10 lg:w-10 lg:justify-center lg:border-s-0 lg:px-0 lg:ps-0',
            )}
          >
            <Icon size={17} className={cn('shrink-0', active ? 'text-primary' : 'text-sidebar-muted')} />
            <span className={cn(collapsed && 'lg:hidden')}>{t(link.key)}</span>
          </Link>
        )
      })}
    </>
  )
}
