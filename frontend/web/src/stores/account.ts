import { create } from 'zustand'
import type { Me } from '../lib/auth'

/** The signed-in account (null in local mode) and how to sign out; set by AuthGate. */
type AccountState = { me: Me | null; signOut: (() => Promise<void>) | null; set: (me: Me | null, signOut: (() => Promise<void>) | null) => void }

export const useAccount = create<AccountState>((set) => ({ me: null, signOut: null, set: (me, signOut) => set({ me, signOut }) }))
