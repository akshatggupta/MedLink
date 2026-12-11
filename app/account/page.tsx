"use client"

import { useState } from "react"
import { useRouter } from "next/navigation"
import { Download, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { ProtectedRoute } from "@/components/protected-route"
import { PrivacyNoticeFull } from "@/components/privacy/PrivacyNotice"
import { useAuth } from "@/lib/auth-context"
import { api, ApiError } from "@/lib/api"
import { formatDateTime } from "@/lib/format"

export default function AccountPage() {
  return (
    <ProtectedRoute>
      <Account />
    </ProtectedRoute>
  )
}

/** P6.17 / P7.11: export my data, delete my account (withdraw consent), privacy notice. */
function Account() {
  const { user, logout } = useAuth()
  const router = useRouter()
  const [exporting, setExporting] = useState(false)
  const [confirmText, setConfirmText] = useState("")
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const exportData = async () => {
    setExporting(true)
    setError(null)
    try {
      const data = await api.exportMe()
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `medlink-my-data-${new Date().toISOString().slice(0, 10)}.json`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Export failed.")
    } finally {
      setExporting(false)
    }
  }

  const deleteAccount = async () => {
    if (confirmText !== "DELETE") return
    setDeleting(true)
    setError(null)
    try {
      await api.deleteMe()
      await logout()
      router.replace("/?account=deleted")
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not delete the account.")
      setDeleting(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 pt-24 pb-20 px-4 sm:px-6 lg:px-8">
      <div className="container mx-auto max-w-3xl space-y-6">
        <h1 className="text-3xl font-bold text-slate-900">Account &amp; privacy</h1>

        <Card className="p-6">
          <h2 className="text-lg font-bold mb-4">Your details</h2>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
            <div>
              <dt className="text-slate-500">Name</dt>
              <dd className="font-medium">{user?.name}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Email</dt>
              <dd className="font-medium break-all">{user?.email}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Role</dt>
              <dd className="font-medium capitalize">{user?.role}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Consent given</dt>
              <dd className="font-medium">
                {user?.consent_at ? formatDateTime(user.consent_at) : "—"}
                {user?.consent_version && <span className="text-slate-500"> (notice {user.consent_version})</span>}
              </dd>
            </div>
          </dl>
        </Card>

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 text-red-800 p-4 text-sm" role="alert">
            {error}
          </div>
        )}

        <Card className="p-6">
          <h2 className="text-lg font-bold mb-2">Download my data</h2>
          <p className="text-sm text-slate-600 mb-4">
            A JSON file with everything MedLink stores about you: your account and your appointments.
          </p>
          <Button onClick={exportData} disabled={exporting} variant="outline" className="gap-2">
            <Download className="w-4 h-4" /> {exporting ? "Preparing…" : "Export my data"}
          </Button>
        </Card>

        <Card className="p-6 border-red-200">
          <h2 className="text-lg font-bold mb-2 text-red-700">Delete my account</h2>
          <p className="text-sm text-slate-600 mb-4">
            This withdraws your consent. Your account is deleted, upcoming appointments are cancelled and past
            appointments are anonymised. This cannot be undone. Type <strong>DELETE</strong> to confirm.
          </p>
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              value={confirmText}
              onChange={(e) => setConfirmText(e.target.value)}
              aria-label="Type DELETE to confirm"
              placeholder="DELETE"
              className="px-3 py-2 border border-input rounded-md text-sm"
            />
            <Button
              onClick={deleteAccount}
              disabled={confirmText !== "DELETE" || deleting}
              className="gap-2 bg-red-600 hover:bg-red-700 text-white"
            >
              <Trash2 className="w-4 h-4" /> {deleting ? "Deleting…" : "Delete my account"}
            </Button>
          </div>
        </Card>

        <Card className="p-6" id="privacy">
          <h2 className="text-lg font-bold mb-4">Privacy notice</h2>
          <PrivacyNoticeFull />
        </Card>
      </div>
    </div>
  )
}
