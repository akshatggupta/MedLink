"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import { CalendarDays, Clock, Save, User } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ProtectedRoute } from "@/components/protected-route"
import { useAuth } from "@/lib/auth-context"
import { api, ApiError, type Appointment, type ScheduleRow } from "@/lib/api"
import { formatDateTime, formatDayKey, formatTime, istDateKey } from "@/lib/format"
import { cn } from "@/lib/utils"

export default function DoctorDashboardPage() {
  return (
    <ProtectedRoute requiredRole="doctor">
      <DoctorDashboard />
    </ProtectedRoute>
  )
}

const STATUS_STYLE: Record<string, string> = {
  scheduled: "bg-green-50 text-green-700",
  completed: "bg-slate-100 text-slate-700",
  cancelled: "bg-red-50 text-red-700",
  no_show: "bg-amber-50 text-amber-700",
}

/** P6.16: today's and upcoming appointments, mark completed / no-show, weekly schedule. */
function DoctorDashboard() {
  const { user } = useAuth()
  const today = istDateKey()
  const [todayList, setTodayList] = useState<Appointment[]>([])
  const [allList, setAllList] = useState<Appointment[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0)
  const [busyId, setBusyId] = useState<string | null>(null)

  const load = useCallback(() => {
    setLoading(true)
    setVersion((v) => v + 1)
  }, [])

  useEffect(() => {
    let alive = true
    Promise.all([api.doctorAppointments(today), api.doctorAppointments()])
      .then(([t, all]) => {
        if (!alive) return
        setTodayList(t.sort((a, b) => +new Date(a.slot_start) - +new Date(b.slot_start)))
        setAllList(all)
        setError(null)
      })
      .catch((e) => alive && setError(e instanceof ApiError ? e.message : "Could not load appointments."))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [today, version])

  const mark = async (a: Appointment, status: "completed" | "no_show") => {
    setBusyId(a.id)
    try {
      await api.setAppointmentStatus(a.id, status)
      load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update the appointment.")
    } finally {
      setBusyId(null)
    }
  }

  const upcoming = allList
    .filter((a) => a.status === "scheduled" && istDateKey(a.slot_start) > today)
    .sort((a, b) => +new Date(a.slot_start) - +new Date(b.slot_start))

  return (
    <div className="min-h-screen bg-slate-50 pt-24 pb-20 px-4 sm:px-6 lg:px-8">
      <div className="container mx-auto max-w-6xl space-y-8">
        <div className="flex flex-col sm:flex-row justify-between sm:items-center gap-4">
          <div>
            <h1 className="text-3xl font-bold text-slate-900">Doctor dashboard</h1>
            <p className="text-slate-500">
              {user?.name} · {user?.email} ·{" "}
              <Link href="/account" className="text-green-700 underline">
                Account &amp; privacy
              </Link>
            </p>
          </div>
        </div>

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 text-red-800 p-4 text-sm" role="alert">
            {error}
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          <section className="bg-white p-6 rounded-2xl border border-slate-100 shadow-sm" data-testid="doctor-today">
            <h3 className="text-lg font-bold text-slate-900 mb-1">Today</h3>
            <p className="text-sm text-slate-500 mb-6">{formatDayKey(today)}</p>
            {loading ? (
              <p className="text-sm text-slate-500">Loading…</p>
            ) : todayList.length === 0 ? (
              <p className="text-sm text-slate-500">No appointments today.</p>
            ) : (
              <div className="space-y-3">
                {todayList.map((a) => (
                  <Row key={a.id} a={a} timeOnly>
                    {a.status === "scheduled" && (
                      <div className="flex gap-2 mt-2">
                        <Button size="sm" variant="outline" disabled={busyId === a.id} onClick={() => mark(a, "completed")}>
                          Mark completed
                        </Button>
                        <Button size="sm" variant="outline" disabled={busyId === a.id} onClick={() => mark(a, "no_show")}>
                          No-show
                        </Button>
                      </div>
                    )}
                  </Row>
                ))}
              </div>
            )}
          </section>

          <section className="bg-white p-6 rounded-2xl border border-slate-100 shadow-sm" data-testid="doctor-upcoming">
            <h3 className="text-lg font-bold text-slate-900 mb-6">Upcoming</h3>
            {loading ? (
              <p className="text-sm text-slate-500">Loading…</p>
            ) : upcoming.length === 0 ? (
              <p className="text-sm text-slate-500">No upcoming appointments.</p>
            ) : (
              <div className="space-y-3">
                {upcoming.map((a) => (
                  <Row key={a.id} a={a} />
                ))}
              </div>
            )}
          </section>
        </div>

        <ScheduleEditor />
      </div>
    </div>
  )
}

function Row({ a, timeOnly, children }: { a: Appointment; timeOnly?: boolean; children?: React.ReactNode }) {
  const patient = a.patient?.name ?? a.patient_name ?? "Patient"
  return (
    <div className="p-4 rounded-xl bg-slate-50 border border-slate-100" data-testid="doctor-appointment">
      <div className="flex flex-wrap items-center gap-2">
        <User className="w-4 h-4 text-slate-400" />
        <span className="font-semibold text-slate-900">{patient}</span>
        <span className={cn("text-xs px-2 py-0.5 rounded-full", STATUS_STYLE[a.status])}>{a.status.replace("_", "-")}</span>
      </div>
      <p className="flex items-center gap-2 mt-1 text-xs text-slate-600">
        <Clock className="w-3 h-3" />
        {timeOnly ? formatTime(a.slot_start) : formatDateTime(a.slot_start)}
      </p>
      {a.notes && <p className="text-xs text-slate-600 mt-1">Note: {a.notes}</p>}
      {children}
    </div>
  )
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

interface DayRow {
  enabled: boolean
  start_time: string
  end_time: string
  slot_minutes: number
}

const blankWeek = (): DayRow[] =>
  WEEKDAYS.map(() => ({ enabled: false, start_time: "10:00", end_time: "17:00", slot_minutes: 30 }))

function ScheduleEditor() {
  const [week, setWeek] = useState<DayRow[]>(blankWeek)
  const [loaded, setLoaded] = useState<"yes" | "unavailable" | "pending">("pending")
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    api
      .getSchedule()
      .then((rows) => {
        const w = blankWeek()
        for (const r of rows) {
          if (r.weekday < 0 || r.weekday > 6) continue
          // one block per weekday in this editor; the first block wins
          if (w[r.weekday].enabled) continue
          w[r.weekday] = {
            enabled: true,
            start_time: r.start_time.slice(0, 5),
            end_time: r.end_time.slice(0, 5),
            slot_minutes: r.slot_minutes,
          }
        }
        setWeek(w)
        setLoaded("yes")
      })
      .catch(() => setLoaded("unavailable"))
  }, [])

  const update = (i: number, patch: Partial<DayRow>) =>
    setWeek((prev) => prev.map((d, j) => (j === i ? { ...d, ...patch } : d)))

  const save = async () => {
    const rows: ScheduleRow[] = week
      .map((d, weekday) => ({ ...d, weekday }))
      .filter((d) => d.enabled)
      .map(({ weekday, start_time, end_time, slot_minutes }) => ({ weekday, start_time, end_time, slot_minutes }))
    const bad = rows.find((r) => r.end_time <= r.start_time)
    if (bad) {
      setMessage({ ok: false, text: `${WEEKDAYS[bad.weekday]}: the end time must be after the start time.` })
      return
    }
    setSaving(true)
    setMessage(null)
    try {
      await api.putSchedule(rows)
      setMessage({ ok: true, text: "Weekly schedule saved. New open slots follow these hours." })
    } catch (e) {
      setMessage({ ok: false, text: e instanceof ApiError ? e.message : "Could not save the schedule." })
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="bg-white p-6 rounded-2xl border border-slate-100 shadow-sm">
      <div className="flex items-center gap-2 mb-1">
        <CalendarDays className="w-5 h-5 text-green-600" />
        <h3 className="text-lg font-bold text-slate-900">Weekly schedule</h3>
      </div>
      <p className="text-sm text-slate-500 mb-6">
        Working hours in IST. Patients can book open slots inside these hours.
        {loaded === "unavailable" && " (Your current schedule could not be loaded; saving replaces it.)"}
      </p>
      <div className="space-y-2">
        {week.map((d, i) => (
          <div key={WEEKDAYS[i]} className="flex flex-wrap items-center gap-3 text-sm">
            <label className="flex items-center gap-2 w-32">
              <input type="checkbox" checked={d.enabled} onChange={(e) => update(i, { enabled: e.target.checked })} />
              {WEEKDAYS[i]}
            </label>
            <input
              type="time"
              aria-label={`${WEEKDAYS[i]} start`}
              value={d.start_time}
              disabled={!d.enabled}
              onChange={(e) => update(i, { start_time: e.target.value })}
              className="border border-input rounded-md px-2 py-1 disabled:opacity-40"
            />
            <span className="text-slate-400">to</span>
            <input
              type="time"
              aria-label={`${WEEKDAYS[i]} end`}
              value={d.end_time}
              disabled={!d.enabled}
              onChange={(e) => update(i, { end_time: e.target.value })}
              className="border border-input rounded-md px-2 py-1 disabled:opacity-40"
            />
            <select
              aria-label={`${WEEKDAYS[i]} slot length`}
              value={d.slot_minutes}
              disabled={!d.enabled}
              onChange={(e) => update(i, { slot_minutes: Number(e.target.value) })}
              className="border border-input rounded-md px-2 py-1 disabled:opacity-40"
            >
              {[10, 15, 20, 30, 45, 60].map((m) => (
                <option key={m} value={m}>
                  {m} min slots
                </option>
              ))}
            </select>
          </div>
        ))}
      </div>
      {message && (
        <p className={cn("text-sm mt-4", message.ok ? "text-green-700" : "text-red-600")} role="status">
          {message.text}
        </p>
      )}
      <Button onClick={save} disabled={saving || loaded === "pending"} className="mt-4 gap-2">
        <Save className="w-4 h-4" /> {saving ? "Saving…" : "Save schedule"}
      </Button>
    </section>
  )
}
