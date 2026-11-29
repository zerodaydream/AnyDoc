import { useMemo } from 'react'
import type { CellRegion, SourceLocation } from '../../lib/api'
import type { Highlight } from '../core/contract'
import type { Mark } from './Grid'

/** Highlights -> washed cell rectangles + one gutter pin per citation (on its first row). `regions` picks the
 * cells a location covers in the sheet on screen (none for another sheet or format). */
export function useGridMarks(hl: Highlight[], regions: (l: SourceLocation) => CellRegion[]) {
  const marks = useMemo<Mark[]>(() => hl.flatMap((h) => regions(h.location).map((r) => ({ ...r, low: !!h.lowConfidence }))), [hl, regions])
  const pins = useMemo(() => {
    const out = new Map<number, { label: string; low: boolean }>()
    for (const h of hl) {
      const r = regions(h.location)[0]
      if (r && h.label && !out.has(r.row_start)) out.set(r.row_start, { label: h.label, low: !!h.lowConfidence })
    }
    return out
  }, [hl, regions])
  return { marks, pins }
}
