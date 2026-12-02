import { createContext, useContext, useMemo } from 'react'
import { api, type Corrections, type CorrectionsChange, type OutlineItem } from '../../lib/api'

/** Where a viewer reads a document's extras from. The owner's app uses the signed-in API; a share page passes its
 * public routes, without `correct` (read-only) and with its own download address. */
export type ViewerSource = {
  key: string // cache key for this document's extras
  outline: () => Promise<OutlineItem[]>
  corrections: () => Promise<Corrections>
  correct?: (change: CorrectionsChange) => Promise<Corrections> // absent: corrections can't be made here
}

const Source = createContext<ViewerSource | null>(null)
export const ViewerSourceProvider = Source.Provider

/** The surrounding source, or the owner's API for `documentId`. */
export function useViewerSource(documentId: string): ViewerSource {
  const given = useContext(Source)
  return useMemo(
    () =>
      given ?? {
        key: documentId,
        outline: () => api.outline(documentId),
        corrections: () => api.corrections(documentId),
        correct: (change) => api.correct(documentId, change),
      },
    [given, documentId],
  )
}

/** A share link's public routes, read-only. */
export function publicSource(token: string): ViewerSource {
  const base = `/api/public/shares/${encodeURIComponent(token)}`
  const get = <T>(path: string) =>
    fetch(`${base}/${path}`).then((r) => {
      if (!r.ok) throw new Error(`Request failed (${r.status}).`)
      return r.json() as Promise<T>
    })
  return { key: `share:${token}`, outline: () => get<OutlineItem[]>('outline'), corrections: () => get<Corrections>('corrections') }
}
