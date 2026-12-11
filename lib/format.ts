/** Indian locale formatting (P6.14 / B10). All clinic times are shown in Asia/Kolkata. */

export const TIME_ZONE = "Asia/Kolkata"
export const IST_OFFSET = "+05:30"

/** Emergency numbers for India (decision D10). */
export const EMERGENCY_NUMBERS = { emergency: "112", ambulance: "108" } as const

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 })

export function formatINR(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return "—"
  return inr.format(amount)
}

function toDate(v: string | Date): Date {
  return typeof v === "string" ? new Date(v) : v
}

/** e.g. "Tue, 8 Dec 2026" */
export function formatDate(v: string | Date): string {
  return toDate(v).toLocaleDateString("en-IN", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: TIME_ZONE,
  })
}

/** e.g. "10:30 am" */
export function formatTime(v: string | Date): string {
  return toDate(v).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: TIME_ZONE })
}

export function formatDateTime(v: string | Date): string {
  return `${formatDate(v)}, ${formatTime(v)}`
}

/** "YYYY-MM-DD" of a moment, in IST. */
export function istDateKey(v: string | Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(toDate(v))
  return parts // en-CA gives YYYY-MM-DD
}

/** Add whole days to a "YYYY-MM-DD" key. */
export function addDays(key: string, days: number): string {
  const [y, m, d] = key.split("-").map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d + days))
  return dt.toISOString().slice(0, 10)
}

/** Midnight IST of a day key as an ISO-8601 string with offset. */
export function istMidnight(key: string): string {
  return `${key}T00:00:00${IST_OFFSET}`
}

/** Label a "YYYY-MM-DD" key, e.g. "Tue, 8 Dec". */
export function formatDayKey(key: string): string {
  return new Date(`${key}T12:00:00${IST_OFFSET}`).toLocaleDateString("en-IN", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: TIME_ZONE,
  })
}

export function formatPercent(p: number): string {
  return `${(p * 100).toFixed(1)}%`
}

export function formatDistance(km: number | null | undefined): string | null {
  if (km === null || km === undefined || Number.isNaN(km)) return null
  return km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`
}
