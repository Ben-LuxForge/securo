/**
 * The household module's id. It is kept out of Securo's MODULE_IDS (whose
 * tests pin the upstream set); the server lists it in a workspace's
 * enabled_modules only when the instance and the workspace both have it on.
 */
import { useWorkspace } from '@/contexts/workspace-context'

export const HOUSEHOLD_MODULE = 'household'

export function useHouseholdOn(): { on: boolean; loading: boolean } {
  const { enabledModules, isLoading } = useWorkspace()
  // Tolerates a partial context (some upstream tests mock useWorkspace with only what they read).
  const modules = (enabledModules ?? []) as readonly string[]
  return { on: modules.includes(HOUSEHOLD_MODULE), loading: Boolean(isLoading) }
}
