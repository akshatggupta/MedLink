"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import { motion } from "framer-motion"
import { ArrowRight, Calendar, Clock, Stethoscope } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ProtectedRoute } from "@/components/protected-route"
import { RescheduleDialog } from "@/components/dashboard/RescheduleDialog"
import { useAuth } from "@/lib/auth-context"
import { api, ApiError, type Appointment } from "@/lib/api"
import { formatDate, formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

const STATUS_STYLE: Record<string, string> = {
  scheduled: "bg-green-50 text-green-700",
  completed: "bg-slate-100 text-slate-700",
  cancelled: "bg-red-50 text-red-700",
  no_show: "bg-amber-50 text-amber-700",
}

const STATUS_LABEL: Record<string, string> = {
  scheduled: "Upcoming",
  completed: "Completed",
  cancelled: "Cancelled",
  no_show: "Missed",
}

export default function DashboardPage() {
  return (
    <ProtectedRoute requiredRole="patient">
      <PatientDashboard />
    </ProtectedRoute>
  )
}

/** P6.15: personal details + upcoming / past appointments (the paper's dashboard), no health tiles. */
function PatientDashboard() {
  const { user } = useAuth()
  // `at` is when the list was fetched; upcoming vs past is judged against it (no Date.now() in render).
  const [data, setData] = useState<{ items: Appointment[]; at: number }>({ items: [], at: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0)
  const [rescheduling, setRescheduling] = useState<Appointment | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  const load = useCallback(() => {
    setLoading(true)
    setVersion((v) => v + 1)
  }, [])

  useEffect(() => {
    let alive = true
    api
      .appointments()
      .then((items) => {
        if (!alive) return
        setData({ items, at: Date.now() })
        setError(null)
      })
      .catch((e) => alive && setError(e instanceof ApiError ? e.message : "Could not load appointments."))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [version])

  const cancel = async (a: Appointment) => {
    if (!window.confirm(`Cancel your appointment on ${formatDateTime(a.slot_start)}?`)) return
    setBusyId(a.id)
    try {
      await api.cancelAppointment(a.id)
      load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not cancel.")
    } finally {
      setBusyId(null)
    }
  }

  const appointments = data.items
  const upcoming = appointments
    .filter((a) => a.status === "scheduled" && new Date(a.slot_start).getTime() >= data.at)
    .sort((a, b) => +new Date(a.slot_start) - +new Date(b.slot_start))
  const past = appointments
    .filter((a) => !upcoming.includes(a))
    .sort((a, b) => +new Date(b.slot_start) - +new Date(a.slot_start))

  return (
    <div className="min-h-screen bg-slate-50 pt-24 pb-20 px-4 sm:px-6 lg:px-8">
      <div className="container mx-auto max-w-6xl">
        <div className="flex flex-col sm:flex-row justify-between sm:items-center gap-4 mb-8">
          <div>
            <h1 className="text-3xl font-bold text-slate-900">Welcome back, {user?.name}</h1>
            <p className="text-slate-500">Your details and appointments.</p>
          </div>
          <Link
            href="/doctors"
            className="px-8 py-4 rounded-full bg-[#22C55E] hover:bg-[#16A34A] text-white shadow-lg shadow-green-500/30 transition-all hover:scale-105 flex items-center gap-2 self-start"
          >
            Book Appointment
            <ArrowRight className="w-4 h-4" />
          </Link>
        </div>

        {/* Personal details */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6 mb-10">
          <Detail label="Full Name">{user?.name || "Not provided"}</Detail>
          <Detail label="Email" small>
            {user?.email}
          </Detail>
          <Detail label="Account Type">
            <span className="text-green-600 capitalize">{user?.role}</span>
          </Detail>
          <Detail label="Member since" small>
            {user?.created_at ? formatDate(user.created_at) : "—"}
            <Link href="/account" className="block text-xs text-green-700 underline mt-1">
              Account &amp; privacy
            </Link>
          </Detail>
        </div>

        {error && (
          <div className="mb-6 rounded-xl border border-red-200 bg-red-50 text-red-800 p-4 text-sm" role="alert">
            {error}
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          <section className="bg-white p-6 rounded-2xl border border-slate-100 shadow-sm" data-testid="upcoming-appointments">
            <h3 className="text-lg font-bold text-slate-900 mb-6">Upcoming Appointments</h3>
            {loading ? (
              <p className="text-sm text-slate-500">Loading…</p>
            ) : upcoming.length === 0 ? (
              <p className="text-sm text-slate-500">
                No upcoming appointments.{" "}
                <Link href="/ai-assistant" className="text-green-700 underline">
                  Describe your symptoms
                </Link>{" "}
                or{" "}
                <Link href="/doctors" className="text-green-700 underline">
                  find a doctor
                </Link>
                .
              </p>
            ) : (
              <div className="space-y-4">
                {upcoming.map((a, i) => (
                  <AppointmentRow key={a.id} a={a} index={i}>
                    <div className="flex gap-2 mt-3">
                      <Button size="sm" variant="outline" onClick={() => setRescheduling(a)} disabled={busyId === a.id}>
                        Reschedule
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="text-red-600 hover:text-red-700"
                        onClick={() => cancel(a)}
                        disabled={busyId === a.id}
                      >
                        Cancel
                      </Button>
                    </div>
                  </AppointmentRow>
                ))}
              </div>
            )}
          </section>

          <section className="bg-white p-6 rounded-2xl border border-slate-100 shadow-sm">
            <h3 className="text-lg font-bold text-slate-900 mb-6">Past Appointments</h3>
            {loading ? (
              <p className="text-sm text-slate-500">Loading…</p>
            ) : past.length === 0 ? (
              <p className="text-sm text-slate-500">No past appointments.</p>
            ) : (
              <div className="space-y-4">
                {past.map((a, i) => (
                  <AppointmentRow key={a.id} a={a} index={i} />
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      <RescheduleDialog
        appointment={rescheduling}
        onClose={() => setRescheduling(null)}
        onDone={() => {
          setRescheduling(null)
          load()
        }}
      />
    </div>
  )
}

function Detail({ label, children, small }: { label: string; children: React.ReactNode; small?: boolean }) {
  return (
    <div className="bg-white p-5 rounded-2xl border border-slate-100 shadow-sm">
      <p className="text-xs text-slate-500 mb-1">{label}</p>
      <div className={cn(small ? "text-sm font-medium break-all" : "text-lg font-bold", "text-slate-900")}>{children}</div>
    </div>
  )
}

function AppointmentRow({ a, index, children }: { a: Appointment; index: number; children?: React.ReactNode }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: Math.min(index, 6) * 0.05 }}
      className="flex items-start gap-4 p-4 rounded-xl bg-slate-50 border border-slate-100"
      data-testid="appointment"
    >
      <div className="w-10 h-10 rounded-full bg-green-100 flex items-center justify-center shrink-0">
        {a.status === "scheduled" ? (
          <Calendar className="w-5 h-5 text-green-600" />
        ) : (
          <Stethoscope className="w-5 h-5 text-slate-500" />
        )}
      </div>
      <div className="flex-grow">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="font-semibold text-slate-900">
            {a.doctor ? (
              <Link href={`/doctor/${encodeURIComponent(a.doctor.id)}`} className="hover:underline">
                {a.doctor.name}
              </Link>
            ) : (
              "Doctor"
            )}
          </h4>
          <span className={cn("text-xs px-2 py-0.5 rounded-full", STATUS_STYLE[a.status])}>
            {STATUS_LABEL[a.status] ?? a.status}
          </span>
        </div>
        {a.doctor?.specialty && <p className="text-sm text-slate-500">{a.doctor.specialty}</p>}
        <div className="flex items-center gap-2 mt-2 text-xs text-slate-600">
          <Clock className="w-3 h-3" />
          {formatDateTime(a.slot_start)}
        </div>
        {children}
      </div>
    </motion.div>
  )
}
