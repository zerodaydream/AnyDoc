import type { Plan } from '../../lib/auth'

/** Whether this account may share links that include the whole document (Pro; no plans = everything allowed). */
export const canShareDocument = (plan: Plan | null) => plan === null || plan.limits.share_document === true

/** Days a link stays live, by what it shares (backend config: SHARE_TTL_DAYS / SHARE_DOCUMENT_TTL_DAYS). */
export const linkDays = (access: 'sources' | 'document') => (access === 'document' ? 7 : 30)
