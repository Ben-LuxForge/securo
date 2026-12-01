import { Navigate } from 'react-router-dom'
import { useHouseholdOn } from '@/household/module'

/** Household pages: reachable only when the workspace has the module on
 *  (like Securo's ModuleRoute, which only knows Securo's own modules). */
export function HouseholdRoute({ children }: { children: React.ReactNode }) {
  const { on, loading } = useHouseholdOn()
  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-screen">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    )
  }
  if (!on) return <Navigate to="/" replace />
  return <>{children}</>
}

/** With the module on, /recurring is the Commitments page (one experience);
 *  off, it is Securo's page, unchanged. */
export function RecurringOrCommitments({ children }: { children: React.ReactNode }) {
  const { on, loading } = useHouseholdOn()
  if (!loading && on) return <Navigate to="/household/commitments" replace />
  return <>{children}</>
}
