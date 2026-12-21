import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, tokenStore } from '../lib/api'
import type { User } from '../types'

interface AuthContextValue {
  user: User | null
  initializing: boolean
  login: (account: string, password: string, remember?: boolean) => Promise<User>
  loginWithCode: (account: string, code: string) => Promise<User>
  logout: () => Promise<void>
  refreshUser: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [initializing, setInitializing] = useState(true)

  useEffect(() => {
    let active = true
    const token = tokenStore.get()
    if (!token) {
      setInitializing(false)
      return
    }
    api
      .me()
      .then((res) => {
        if (active) setUser(res.user)
      })
      .catch(() => {
        tokenStore.clear()
        if (active) setUser(null)
      })
      .finally(() => {
        if (active) setInitializing(false)
      })
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    const handler = () => {
      tokenStore.clear()
      setUser(null)
    }
    window.addEventListener('hengqi:unauthorized', handler)
    return () => window.removeEventListener('hengqi:unauthorized', handler)
  }, [])

  const login = useCallback(async (account: string, password: string, remember = true) => {
    const res = await api.login(account, password)
    tokenStore.set(res.token, remember)
    setUser(res.user)
    return res.user
  }, [])

  const loginWithCode = useCallback(async (account: string, code: string) => {
    const res = await api.loginWithCode(account, code)
    tokenStore.set(res.token, true)
    setUser(res.user)
    return res.user
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.logout()
    } catch {
      // Local logout should always succeed, even if the backend is unreachable.
    }
    tokenStore.clear()
    setUser(null)
  }, [])

  const refreshUser = useCallback(async () => {
    try {
      const res = await api.me()
      setUser(res.user)
    } catch {
      // Keep the current user on transient refresh errors.
    }
  }, [])

  const value = useMemo<AuthContextValue>(
    () => ({ user, initializing, login, loginWithCode, logout, refreshUser }),
    [user, initializing, login, loginWithCode, logout, refreshUser],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
