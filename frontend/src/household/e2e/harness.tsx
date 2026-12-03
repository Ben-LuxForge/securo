/**
 * Development-only page for the scripted browser check: the month page with
 * the real stylesheet, router, query client and English strings, inside a
 * header as tall as Securo's mobile header. The API is answered by the
 * check script (Playwright routes), so no server or data is needed.
 */
import { StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router-dom'
import '@/index.css'
import i18n, { i18nReady } from '@/lib/i18n'
import { WorkspaceContext } from '@/contexts/workspace-context'
import '@/household/i18n'
import MonthPage from '@/household/pages/month'

const workspace = {
  current: null, workspaces: [], isLoading: false, loadFailed: false, role: 'owner' as const,
  canManage: true, canWrite: true, enabledModules: [], hasModule: () => true,
  switchWorkspace: async () => {}, refresh: async () => {},
}

// eslint-disable-next-line react-refresh/only-export-components -- an entry page, never hot-reloaded as a module
function Shell({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <I18nextProvider i18n={i18n}>
        <WorkspaceContext.Provider value={workspace as never}>
          <MemoryRouter>
            <div className="min-h-screen bg-background text-foreground">
              <header className="h-14 border-b" data-testid="app-header" />
              <main className="p-4">{children}</main>
            </div>
          </MemoryRouter>
        </WorkspaceContext.Provider>
      </I18nextProvider>
    </QueryClientProvider>
  )
}

const root = typeof document !== 'undefined' ? document.getElementById('household-harness') : null
if (root) {
  void i18nReady.then(() => createRoot(root).render(<StrictMode><Shell><MonthPage /></Shell></StrictMode>))
}
