import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { authApi } from '../lib/auth'
import { useAccount } from '../stores/account'

/** The signed-in user's picture, or the first letter of their name when they have none (or it fails to load). */
export function Avatar({ size = 28, className = '' }: { size?: number; className?: string }) {
  const me = useAccount((s) => s.me)
  const q = useQuery({ queryKey: ['me'], queryFn: authApi.me, enabled: !!me, initialData: me ?? undefined, staleTime: 30_000 })
  const version = q.data?.avatar ?? null
  const [broken, setBroken] = useState<string | null>(null)
  const name = q.data?.username ?? q.data?.email ?? 'Account'
  const box = { width: `${size / 16}rem`, height: `${size / 16}rem` }
  if (version && broken !== version) {
    return (
      <img
        src={`/api/profile/avatar?v=${version}`}
        alt=""
        style={box}
        onError={() => setBroken(version)}
        className={`shrink-0 rounded-full bg-surface object-cover ${className}`}
      />
    )
  }
  return (
    <span
      style={{ ...box, fontSize: `${size / 2.4 / 16}rem` }}
      className={`grid shrink-0 place-items-center rounded-full bg-surface font-medium text-fg ${className}`}
      aria-hidden
    >
      {name.slice(0, 1).toUpperCase()}
    </span>
  )
}
