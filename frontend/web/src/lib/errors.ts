import type { ErrorEvent } from '@sentry/browser'

/** Page path with share tokens and ids replaced, so a report never carries a working link. */
export function route(path: string): string {
  if (path.startsWith('/s/')) return '/s/:token'
  return path.replace(/[0-9a-f-]{16,}|[A-Za-z0-9_-]{24,}/gi, ':id')
}

/** Keep exception types and stack frames; drop messages, the page URL, breadcrumbs, user and extras (D35). */
export function scrub(event: ErrorEvent): ErrorEvent {
  for (const e of event.exception?.values ?? []) {
    e.value = ''
    for (const f of e.stacktrace?.frames ?? []) delete f.vars
  }
  delete event.message
  delete event.request
  event.user = { ip_address: null } // null, not absent: Sentry then infers neither the IP nor a location
  delete event.breadcrumbs
  delete event.extra
  event.tags = { ...event.tags, page: route(location.pathname) }
  return event
}
