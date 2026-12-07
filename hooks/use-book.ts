"use client"

import { useState } from "react"
import { usePathname, useRouter } from "next/navigation"
import { api, ApiError, type Appointment } from "@/lib/api"

/**
 * One submit path for every booking surface (BookingForm, BookingModal):
 * 401 → login and come back; 409 → "slot just taken" and refresh the slots.
 */
export function useBook(onConflict: () => void) {
  const router = useRouter()
  const pathname = usePathname()
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [booked, setBooked] = useState<Appointment | null>(null)

  const book = async (doctorId: string, slotStart: string, notes?: string) => {
    setSubmitting(true)
    setError(null)
    try {
      const appt = await api.book({ doctor_id: doctorId, slot_start: slotStart, notes: notes?.trim() || undefined })
      setBooked(appt)
      return appt
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        router.push(`/login?next=${encodeURIComponent(pathname || "/doctors")}`)
      } else if (e instanceof ApiError && e.status === 409) {
        setError("Sorry, that slot was just taken. The list has been refreshed — please pick another time.")
        onConflict()
      } else if (e instanceof ApiError && e.status === 403) {
        setError("Only patient accounts can book appointments.")
      } else {
        setError(e instanceof ApiError ? e.message : "Booking failed. Please try again.")
      }
      return null
    } finally {
      setSubmitting(false)
    }
  }

  return { book, submitting, error, booked, reset: () => setBooked(null) }
}
