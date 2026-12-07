"use client"

import type React from "react"
import { useEffect } from "react"
import { usePathname, useRouter } from "next/navigation"
import { homeForRole, useAuth } from "@/lib/auth-context"
import type { Role } from "@/lib/api"

interface ProtectedRouteProps {
  children: React.ReactNode
  /** Omit to allow any logged-in user. */
  requiredRole?: Role
}

/** B5 fix: uses the context's `loading` and `user.role`; returns to the page after login. */
export function ProtectedRoute({ children, requiredRole }: ProtectedRouteProps) {
  const { user, loading } = useAuth()
  const router = useRouter()
  const pathname = usePathname()

  const wrongRole = !!user && !!requiredRole && user.role !== requiredRole

  useEffect(() => {
    if (loading) return
    if (!user) router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`)
    else if (wrongRole) router.replace(homeForRole(user.role))
  }, [user, loading, wrongRole, router, pathname])

  if (loading || !user || wrongRole) {
    return (
      <div className="flex items-center justify-center min-h-[60vh] pt-24">
        <div className="text-center">
          <div className="w-12 h-12 border-4 border-green-600 border-t-transparent rounded-full animate-spin mx-auto mb-4" />
          <p className="text-slate-500">{loading ? "Loading..." : "Redirecting..."}</p>
        </div>
      </div>
    )
  }

  return <>{children}</>
}
