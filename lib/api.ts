/**
 * Typed client for the MedLink FastAPI backend (plan/03-target-architecture.md §5).
 *
 * - Browser: relative `/api/v1/...`, proxied by the Next.js rewrite (same origin, cookies work).
 * - Server components: absolute `${BACKEND_URL}/api/v1/...` (BACKEND_URL is server-only).
 * - Auth lives in httpOnly cookies set by the backend; nothing is kept in localStorage.
 * - Every failure is thrown as one shape: `ApiError`.
 * - A 401 triggers one `POST /auth/refresh` and one retry.
 */

// ---------------------------------------------------------------- types

export type Role = "patient" | "doctor" | "admin"

export interface User {
  id: string
  email: string
  name: string
  role: Role
  phone?: string | null
  consent_at?: string | null
  consent_version?: string | null
  created_at?: string | null
  /** For doctor accounts: the linked doctors.id, if the backend provides it. */
  doctor_id?: string | null
}

export interface Specialty {
  id: number
  name: string
  icon?: string | null
}

export interface Doctor {
  id: string
  name: string
  /** Specialty name (the backend may also send an object; see normaliseDoctor). */
  specialty: string
  specialty_id?: number | null
  qualifications?: string | null
  bio?: string | null
  experience_years?: number | null
  fee_inr?: number | null
  clinic_name?: string | null
  address?: string | null
  city?: string | null
  lat?: number | null
  lng?: number | null
  languages?: string[]
  rating?: number | null
  image_url?: string | null
  distance_km?: number | null
  next_slot?: string | null
}

export interface DoctorPage {
  items: Doctor[]
  total: number | null
  page: number
}

export interface Slot {
  start: string // ISO-8601 with offset
  end?: string | null
}

export type AppointmentStatus = "scheduled" | "completed" | "cancelled" | "no_show"

export interface Appointment {
  id: string
  doctor_id: string
  slot_start: string
  slot_end?: string | null
  status: AppointmentStatus
  notes?: string | null
  doctor?: { id: string; name: string; specialty?: string | null; clinic_name?: string | null } | null
  patient?: { id?: string | null; name?: string | null } | null
  patient_name?: string | null
}

export interface ScheduleRow {
  weekday: number // 0 = Monday … 6 = Sunday
  start_time: string // "HH:MM"
  end_time: string
  slot_minutes: number
}

export type ChatStatus = "ok" | "out_of_scope" | "insufficient_evidence"
export type Urgency = "emergency" | "urgent" | "routine" | "self_care"

export interface MatchedSymptom {
  name: string
  matched_from: string
  score: number
}

export interface PredictionRow {
  disease: string
  probability: number
}

export interface SourceRow {
  title: string
  url: string
  similarity: number
}

export interface RecommendedDoctor {
  id: string
  name: string
  specialty: string
  distance_km?: number | null
  next_slot?: string | null
}

export interface ChatResponse {
  session_id: string
  status: ChatStatus
  reply: string
  llm_provider: string
  symptoms: MatchedSymptom[]
  all_symptoms_in_session: string[]
  predictions: PredictionRow[]
  specialty: string | null
  urgency: Urgency | null
  follow_up: { symptom: string; question: string } | null
  sources: SourceRow[]
  recommended_doctors: RecommendedDoctor[]
  disclaimer: string
}

export interface ChatRequest {
  message: string
  session_id?: string
  lat?: number
  lng?: number
  /** Hint for the backend when the message answers the last follow-up question. */
  follow_up_answer?: { symptom: string; answer: boolean }
}

// ---------------------------------------------------------------- errors

export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.detail = detail
  }

  get isNetwork() {
    return this.status === 0
  }
}

function messageFromDetail(status: number, body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail
    if (typeof d === "string") return d
    if (Array.isArray(d) && d.length && typeof d[0] === "object" && d[0] && "msg" in d[0]) {
      return d.map((e) => String((e as { msg: unknown }).msg)).join("; ")
    }
  }
  if (body && typeof body === "object" && "message" in body) {
    const m = (body as { message: unknown }).message
    if (typeof m === "string") return m
  }
  if (status === 401) return "Please log in to continue."
  if (status === 403) return "You do not have permission to do that."
  if (status === 404) return "Not found."
  if (status === 409) return "That conflicts with the current state. Please refresh."
  if (status === 429) return "Too many requests. Please wait a moment and try again."
  if (status >= 500) return "The server had a problem. Please try again shortly."
  return `Request failed (${status}).`
}

// ---------------------------------------------------------------- core fetch

const isServer = typeof window === "undefined"

export function apiBase(): string {
  if (isServer) {
    const backend = process.env.BACKEND_URL || "http://localhost:8000"
    return `${backend.replace(/\/$/, "")}/api/v1`
  }
  return "/api/v1"
}

type Query = Record<string, string | number | boolean | null | undefined>

function withQuery(path: string, query?: Query): string {
  if (!query) return path
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue
    qs.set(k, String(v))
  }
  const s = qs.toString()
  return s ? `${path}?${s}` : path
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE"
  body?: unknown
  query?: Query
  /** Skip the refresh-and-retry on 401 (used by the auth endpoints themselves). */
  noRefresh?: boolean
  signal?: AbortSignal
  init?: RequestInit
}

let refreshInFlight: Promise<boolean> | null = null

async function tryRefresh(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = fetch(`${apiBase()}/auth/refresh`, {
      method: "POST",
      credentials: "include",
    })
      .then((r) => r.ok)
      .catch(() => false)
      .finally(() => {
        setTimeout(() => {
          refreshInFlight = null
        }, 0)
      })
  }
  return refreshInFlight
}

async function rawRequest(path: string, opts: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" }
  let body: BodyInit | undefined
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json"
    body = JSON.stringify(opts.body)
  }
  try {
    return await fetch(`${apiBase()}${withQuery(path, opts.query)}`, {
      method: opts.method ?? "GET",
      credentials: "include",
      headers,
      body,
      signal: opts.signal,
      cache: "no-store",
      ...opts.init,
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e
    throw new ApiError(0, "Cannot reach the MedLink server. Please check your connection and try again.", e)
  }
}

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  let res = await rawRequest(path, opts)
  if (res.status === 401 && !opts.noRefresh && !isServer) {
    if (await tryRefresh()) res = await rawRequest(path, opts)
  }
  if (res.status === 204) return undefined as T
  const text = await res.text()
  let data: unknown = undefined
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }
  if (!res.ok) throw new ApiError(res.status, messageFromDetail(res.status, data), data)
  return data as T
}

// ---------------------------------------------------------------- normalisers
// The contract leaves some shapes open (list wrappers, slot shape, nested specialty).
// These accept the reasonable variants so the UI does not break on a small difference.

type Loose = Record<string, unknown>

export function normaliseDoctor(raw: Loose): Doctor {
  const spec = raw.specialty as unknown
  const specialty =
    typeof spec === "string"
      ? spec
      : spec && typeof spec === "object" && "name" in (spec as Loose)
        ? String((spec as Loose).name)
        : String(raw.specialty_name ?? "")
  const num = (v: unknown) => (v === null || v === undefined || v === "" ? null : Number(v))
  return {
    ...(raw as unknown as Doctor),
    id: String(raw.id),
    name: String(raw.name ?? ""),
    specialty,
    rating: num(raw.rating),
    fee_inr: num(raw.fee_inr),
    lat: num(raw.lat),
    lng: num(raw.lng),
    distance_km: num(raw.distance_km),
    experience_years: num(raw.experience_years),
    languages: Array.isArray(raw.languages) ? (raw.languages as string[]) : [],
  }
}

function listOf(raw: unknown): unknown[] {
  if (Array.isArray(raw)) return raw
  if (raw && typeof raw === "object") {
    for (const key of ["items", "results", "data", "doctors", "slots", "appointments"]) {
      const v = (raw as Loose)[key]
      if (Array.isArray(v)) return v
    }
  }
  return []
}

function normaliseSlots(raw: unknown): Slot[] {
  return listOf(raw)
    .map((s): Slot | null => {
      if (typeof s === "string") return { start: s }
      const o = s as Loose
      const start = o.start ?? o.slot_start ?? o.starts_at
      if (typeof start !== "string") return null
      const end = o.end ?? o.slot_end ?? null
      return { start, end: typeof end === "string" ? end : null }
    })
    .filter((s): s is Slot => s !== null)
}

function normaliseAppointment(raw: Loose): Appointment {
  const doctor = raw.doctor as Loose | undefined
  return {
    ...(raw as unknown as Appointment),
    id: String(raw.id),
    doctor_id: String(raw.doctor_id ?? doctor?.id ?? ""),
    doctor: doctor
      ? {
          id: String(doctor.id ?? raw.doctor_id ?? ""),
          name: String(doctor.name ?? ""),
          specialty:
            typeof doctor.specialty === "string"
              ? doctor.specialty
              : ((doctor.specialty as Loose | undefined)?.name as string | undefined) ?? null,
          clinic_name: (doctor.clinic_name as string | undefined) ?? null,
        }
      : raw.doctor_name
        ? { id: String(raw.doctor_id ?? ""), name: String(raw.doctor_name), specialty: (raw.specialty as string) ?? null }
        : null,
  }
}

export function normaliseChat(raw: Loose): ChatResponse {
  return {
    session_id: String(raw.session_id ?? ""),
    status: (raw.status as ChatStatus) ?? "ok",
    reply: String(raw.reply ?? ""),
    llm_provider: String(raw.llm_provider ?? "template"),
    symptoms: (raw.symptoms as MatchedSymptom[]) ?? [],
    all_symptoms_in_session: (raw.all_symptoms_in_session as string[]) ?? [],
    predictions: (raw.predictions as PredictionRow[]) ?? [],
    specialty: (raw.specialty as string | null) ?? null,
    urgency: (raw.urgency as Urgency | null) ?? null,
    follow_up: (raw.follow_up as ChatResponse["follow_up"]) ?? null,
    sources: (raw.sources as SourceRow[]) ?? [],
    recommended_doctors: (raw.recommended_doctors as RecommendedDoctor[]) ?? [],
    disclaimer: String(raw.disclaimer ?? ""),
  }
}

// ---------------------------------------------------------------- endpoints

export const api = {
  // auth
  register: (body: { email: string; password: string; name: string; role: "patient" | "doctor"; consent: boolean }) =>
    request<unknown>("/auth/register", { method: "POST", body, noRefresh: true }),
  login: (body: { email: string; password: string }) =>
    request<unknown>("/auth/login", { method: "POST", body, noRefresh: true }),
  logout: () => request<unknown>("/auth/logout", { method: "POST", noRefresh: true }),
  me: () => request<User>("/me"),
  updateMe: (body: Partial<Pick<User, "name" | "phone">>) => request<User>("/me", { method: "PATCH", body }),
  exportMe: () => request<unknown>("/me/export"),
  deleteMe: () => request<unknown>("/me", { method: "DELETE" }),

  // doctors
  specialties: async (): Promise<Specialty[]> => listOf(await request<unknown>("/specialties")) as unknown as Specialty[],
  doctors: async (q: {
    specialty?: string
    q?: string
    lat?: number
    lng?: number
    radius_km?: number
    page?: number
  }): Promise<DoctorPage> => {
    const raw = await request<unknown>("/doctors", { query: q })
    const items = listOf(raw).map((d) => normaliseDoctor(d as Loose))
    const total = raw && typeof raw === "object" && "total" in (raw as Loose) ? Number((raw as Loose).total) : null
    return { items, total, page: q.page ?? 1 }
  },
  doctor: async (id: string, init?: RequestInit): Promise<Doctor> =>
    normaliseDoctor(await request<Loose>(`/doctors/${encodeURIComponent(id)}`, { init })),
  slots: async (id: string, from: string, to: string, signal?: AbortSignal): Promise<Slot[]> =>
    normaliseSlots(await request<unknown>(`/doctors/${encodeURIComponent(id)}/slots`, { query: { from, to }, signal })),

  // appointments (patient)
  book: (body: { doctor_id: string; slot_start: string; notes?: string }) =>
    request<Loose>("/appointments", { method: "POST", body }).then(normaliseAppointment),
  appointments: async (status?: AppointmentStatus): Promise<Appointment[]> =>
    listOf(await request<unknown>("/appointments", { query: { status } })).map((a) => normaliseAppointment(a as Loose)),
  cancelAppointment: (id: string) =>
    request<Loose>(`/appointments/${encodeURIComponent(id)}`, { method: "PATCH", body: { action: "cancel" } }),
  rescheduleAppointment: (id: string, slot_start: string) =>
    request<Loose>(`/appointments/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: { action: "reschedule", slot_start },
    }),

  // doctor side
  doctorAppointments: async (date?: string): Promise<Appointment[]> =>
    listOf(await request<unknown>("/doctor/appointments", { query: { date } })).map((a) => normaliseAppointment(a as Loose)),
  setAppointmentStatus: (id: string, status: "completed" | "no_show") =>
    request<Loose>(`/doctor/appointments/${encodeURIComponent(id)}`, { method: "PATCH", body: { status } }),
  /** Not in the §5 table; used when the backend offers it, otherwise the editor starts empty. */
  getSchedule: async (): Promise<ScheduleRow[]> =>
    listOf(await request<unknown>("/doctor/schedule")) as unknown as ScheduleRow[],
  putSchedule: (rows: ScheduleRow[]) => request<unknown>("/doctor/schedule", { method: "PUT", body: rows }),

  // pipeline
  chat: async (body: ChatRequest): Promise<ChatResponse> =>
    normaliseChat(await request<Loose>("/chat", { method: "POST", body })),
  predict: async (symptoms: string[]): Promise<ChatResponse> =>
    normaliseChat(await request<Loose>("/predict", { method: "POST", body: { symptoms } })),
  symptoms: async (q: string, signal?: AbortSignal): Promise<string[]> => {
    const raw = await request<unknown>("/symptoms", { query: { q }, signal })
    return listOf(raw).map((s) => (typeof s === "string" ? s : String((s as Loose).name ?? "")))
  },
}
