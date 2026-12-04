import { dedupeIntegration, globalHandlersIntegration, init, linkedErrorsIntegration } from '@sentry/browser'
import { scrub } from './errors'

/** Uncaught errors and rejections to Sentry. main.tsx loads this only when VITE_SENTRY_DSN is set (D35). */
export function startErrorReports(dsn: string): void {
  init({
    dsn,
    environment: import.meta.env.VITE_SENTRY_ENVIRONMENT || import.meta.env.MODE,
    release: import.meta.env.VITE_SENTRY_RELEASE || undefined,
    // No defaults: they add the page URL, console and click breadcrumbs, and fetch URLs holding share tokens.
    defaultIntegrations: false,
    dataCollection: { userInfo: false },
    integrations: [globalHandlersIntegration(), linkedErrorsIntegration(), dedupeIntegration()],
    beforeSend: scrub,
    beforeBreadcrumb: () => null,
  })
}
