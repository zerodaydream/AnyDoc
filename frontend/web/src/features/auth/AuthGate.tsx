import { useQueryClient } from '@tanstack/react-query'
import type { Session, SupabaseClient } from '@supabase/supabase-js'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { arrival, AuthError, authApi, onSignedOut, setToken, supabaseClient, type AuthConfig } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { PendingDeletion } from './PendingDeletion'
import { AuthScreen, type Screen } from './SignIn'

type Gate =
  | { kind: 'loading' }
  | { kind: 'local' }
  | { kind: 'in' }
  | { kind: 'screen'; screen: Screen; cfg: AuthConfig; client: SupabaseClient; email?: string; message?: string }
  | { kind: 'error'; message: string }

/** Shows the app only to a signed-in, invited user (Supabase mode); local mode passes straight through. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [gate, setGate] = useState<Gate>({ kind: 'loading' })
  const queryClient = useQueryClient()
  const setAccount = useAccount((s) => s.set)
  const pendingUntil = useAccount((s) => s.me?.deletion_scheduled_for)
  const ctx = useRef<{ cfg: AuthConfig; client: SupabaseClient } | null>(null)
  const recovering = useRef(false) // opened from a reset email: stay on "new password" until the password is changed
  const finishing = useRef(arrival.type === 'invite') // opened from an invite: pick a username and password first
  const linkError = useRef(arrival.error) // a link that failed (expired, used): said once on the sign-in screen

  const show = useCallback((screen: Screen, email?: string, message?: string) => {
    if (ctx.current) setGate({ kind: 'screen', screen, ...ctx.current, email, message })
  }, [])

  const signOut = useCallback(async () => {
    await ctx.current?.client.auth.signOut()
  }, [])

  const enter = useCallback(
    async (session: Session) => {
      try {
        const me = await authApi.startSession(session)
        if (recovering.current) return // a reset link arrived meanwhile: its screen wins
        if (finishing.current) return show('finish', me.email ?? undefined)
        setAccount(me, signOut)
        setGate({ kind: 'in' })
      } catch (e) {
        setToken(null)
        if (e instanceof AuthError && e.code === 'not_invited') show('not_invited', session.user.email ?? undefined)
        else show('sign_in', undefined, e instanceof Error ? e.message : 'Sign-in failed. Try again.')
      }
    },
    [setAccount, show, signOut],
  )

  useEffect(() => {
    let off: (() => void) | undefined
    let alive = true
    ;(async () => {
      try {
        const cfg = await authApi.config()
        if (cfg.provider !== 'supabase') {
          if (alive) setGate({ kind: 'local' })
          return
        }
        const client = await supabaseClient(cfg)
        ctx.current = { cfg, client }
        const { data } = client.auth.onAuthStateChange((event, session) => {
          // Supabase calls this synchronously inside its own lock: defer any further Supabase call.
          setTimeout(() => {
            if (!alive) return
            if (event === 'PASSWORD_RECOVERY') {
              recovering.current = true
              return show('recovery')
            }
            if (event === 'SIGNED_OUT' || !session) {
              recovering.current = false
              setToken(null)
              setAccount(null, null)
              queryClient.clear()
              void authApi.logout()
              const message = linkError.current ?? undefined
              linkError.current = null
              if (message) history.replaceState(null, '', location.pathname + location.search)
              return show('sign_in', undefined, message)
            }
            if (event === 'TOKEN_REFRESHED') return void authApi.startSession(session).catch(() => undefined)
            if (event === 'USER_UPDATED') recovering.current = finishing.current = false
            if (recovering.current) return
            if (event === 'SIGNED_IN' || event === 'INITIAL_SESSION' || event === 'USER_UPDATED') void enter(session)
          }, 0)
        })
        off = () => data.subscription.unsubscribe()
      } catch {
        if (alive) setGate({ kind: 'error', message: 'EveryDoc can’t reach its server. Check your connection and reload.' })
      }
    })()
    const stop = onSignedOut(() => void ctx.current?.client.auth.signOut())
    return () => {
      alive = false
      off?.()
      stop()
    }
  }, [enter, queryClient, setAccount, show])

  // Signed in to an account scheduled for deletion (at sign-in, or just now from the profile): restore or sign out.
  if (gate.kind === 'in' && pendingUntil)
    return (
      <PendingDeletion
        until={pendingUntil}
        onSignOut={() => void signOut()}
        onRestore={async () => {
          await authApi.restoreAccount()
          setAccount(await authApi.me(), signOut)
        }}
      />
    )
  if (gate.kind === 'local' || gate.kind === 'in') return <>{children}</>
  if (gate.kind === 'screen')
    return <AuthScreen screen={gate.screen} cfg={gate.cfg} client={gate.client} email={gate.email} message={gate.message} onScreen={show} />
  if (gate.kind === 'error')
    return (
      <div className="grid h-full place-items-center p-6 text-center text-[0.875rem] text-muted" role="alert">
        {gate.message}
      </div>
    )
  return <div className="h-full" aria-busy="true" aria-label="Loading" />
}
