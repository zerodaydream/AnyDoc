import '@fontsource-variable/hanken-grotesk'
import '@fontsource-variable/source-serif-4'
import '@fontsource-variable/jetbrains-mono'
import './index.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { AuthGate } from './features/auth/AuthGate'
import { FileDrop } from './features/home/FileDrop'
import { StopAnswerDialog } from './features/chat/StopAnswerDialog'
import { PlansDialog } from './features/plans/PlansDialog'
import { ManageLinksDialog } from './features/share/ManageLinksDialog'
import { SharedView } from './features/share/SharedView'
import { Toaster } from './components/ui/Toaster'

const sentryDsn = import.meta.env.VITE_SENTRY_DSN
if (sentryDsn) void import('./lib/sentry').then((m) => m.startErrorReports(sentryDsn))

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 5_000, retry: 1, refetchOnWindowFocus: false } } })

// A share link (/s/<token>) opens the public read-only page, outside sign-in. Moving between it and the app reloads.
// (index.html has already turned old #/ links into these paths.)
const SHARE = /^\/s\/([A-Za-z0-9_-]{16,64})$/
const shared = location.pathname.match(SHARE)?.[1]
if (shared) document.documentElement.classList.add('ad-page')
window.addEventListener('popstate', () => {
  if (SHARE.test(location.pathname) !== !!shared) location.reload()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      {shared ? (
        <SharedView token={shared} />
      ) : (
        <AuthGate>
          <FileDrop>
            <App />
          </FileDrop>
          <PlansDialog />
          <StopAnswerDialog />
          <ManageLinksDialog />
          <Toaster />
        </AuthGate>
      )}
    </QueryClientProvider>
  </StrictMode>,
)
