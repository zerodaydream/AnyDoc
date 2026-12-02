import { Feather, ListMinus, ListPlus, type LucideIcon } from 'lucide-react'
import type { RewriteStyle } from '../../lib/api'

/** The "answer it again" options, in menu order. The label also marks the new turn's question. */
export const REWRITES: { style: RewriteStyle; label: string; hint: string; Icon: LucideIcon }[] = [
  { style: 'detail', label: 'More detail', hint: 'A fuller answer with specifics', Icon: ListPlus },
  { style: 'shorter', label: 'Shorter', hint: 'Just the key points', Icon: ListMinus },
  { style: 'simpler', label: 'Simpler', hint: 'Plain words, terms explained', Icon: Feather },
]
