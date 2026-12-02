import { LoaderCircle } from 'lucide-react'

/** Small turning circle for work in progress; still when the reader prefers less motion. */
export function Spinner({ size = 14, className = '' }: { size?: number; className?: string }) {
  return <LoaderCircle size={size} aria-hidden className={`animate-spin motion-reduce:animate-none ${className}`} />
}
