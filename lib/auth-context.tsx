"use client"

/**
 * Cookie-backed auth (P6.3). The backend sets httpOnly cookies on login; this context only
 * mirrors `GET /me` in memory. Nothing about the user is written to localStorage.
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react"
import { api, ApiError, type User } from "@/lib/api"

export type SignupRole = "patient" | "doctor"

export interface SignupInput {
  email: string
  password: string
  name: string
  role: SignupRole
  consent: boolean
}

interface AuthContextType {
  user: User | null
  loading: boolean
  login: (email: string, password: string) => Promise<User>
  signup: (input: SignupInput) => Promise<User>
  logout: () => Promise<void>
  refreshUser: () => Promise<User | null>
}

const AuthContext = createContext<AuthContextType | undefined>(undefined)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  const refreshUser = useCallback(async () => {
    try {
      const me = await api.me()
      setUser(me)
      return me
    } catch (e) {
      // 401 = not logged in; network errors also leave the user logged out in the UI.
      if (!(e instanceof ApiError)) console.error(e)
      setUser(null)
      return null
    }
  }, [])

  useEffect(() => {
    let alive = true
    api
      .me()
      .then((me) => alive && setUser(me))
      .catch(() => alive && setUser(null))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    await api.login({ email, password })
    const me = await api.me()
    setUser(me)
    return me
  }, [])

  const signup = useCallback(
    async (input: SignupInput) => {
      if (!input.consent) throw new ApiError(400, "Please read the privacy notice and tick the consent box.")
      await api.register(input)
      // Register may or may not set cookies; logging in afterwards works either way.
      return login(input.email, input.password)
    },
    [login],
  )

  const logout = useCallback(async () => {
    try {
      await api.logout()
    } catch {
      // ignore: the cookies are cleared server-side when reachable
    }
    setUser(null)
  }, [])

  const value = useMemo(
    () => ({ user, loading, login, signup, logout, refreshUser }),
    [user, loading, login, signup, logout, refreshUser],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error("useAuth must be used inside AuthProvider")
  return context
}

/** Where a user of this role lands after login. */
export function homeForRole(role: User["role"] | undefined): string {
  return role === "doctor" ? "/doctor-dashboard" : "/dashboard"
}

/** Only allow same-site relative return paths (no open redirects). */
export function safeNext(next: string | null | undefined): string | null {
  if (!next) return null
  if (!next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null
  return next
}
