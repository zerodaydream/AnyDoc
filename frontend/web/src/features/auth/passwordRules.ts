/** The new-password rule and a 0–4 strength score, shared by the sign-up, finish and reset forms. */

export const MIN_PASSWORD = 8
export const LEVELS = ['Bad', 'Weak', 'Fair', 'Strong', 'Very strong'] as const

/** The four rules a new password must meet, in display order. */
export function passwordRules(pw: string): { label: string; ok: boolean }[] {
  return [
    { label: `${MIN_PASSWORD}+ characters`, ok: pw.length >= MIN_PASSWORD },
    { label: 'Lowercase', ok: /[a-z]/.test(pw) },
    { label: 'Uppercase', ok: /[A-Z]/.test(pw) },
    { label: 'Symbol', ok: /[^A-Za-z0-9]/.test(pw) },
  ]
}

/** 0 (Bad) to 4 (Very strong). Below Fair until every rule is met; length and digits add strength past that. */
export function strength(pw: string): number {
  const met = passwordRules(pw).filter((r) => r.ok).length
  if (met < 4) return met <= 2 ? 0 : 1
  const extra = [/[0-9]/.test(pw), pw.length >= 12, pw.length >= 16].filter(Boolean).length
  return extra === 0 ? 2 : extra === 1 ? 3 : 4
}
