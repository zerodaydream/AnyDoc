/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Sentry browser DSN (public by design). Empty: no error reports and no SDK download. */
  readonly VITE_SENTRY_DSN?: string
  readonly VITE_SENTRY_ENVIRONMENT?: string
  readonly VITE_SENTRY_RELEASE?: string
}
