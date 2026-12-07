"use client"

import type React from "react"
import { useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { Doctor } from "@/lib/api"
import { formatDateTime, formatINR, istDateKey } from "@/lib/format"
import { useAuth } from "@/lib/auth-context"
import { useSlots } from "@/hooks/use-slots"
import { useBook } from "@/hooks/use-book"
import { SlotPicker } from "@/components/doctors/SlotPicker"

interface BookingFormProps {
  doctor: Doctor
  /** Pre-selected slot, e.g. the chat's `next_slot` deep link. */
  initialSlot?: string | null
  onSuccess?: () => void
}

export function BookingForm({ doctor, initialSlot, onSuccess }: BookingFormProps) {
  const { user } = useAuth()
  const pathname = usePathname()
  // Ignore a deep-linked slot that is already in the past (checked once, at mount).
  const [validInitial] = useState(() =>
    initialSlot && new Date(initialSlot).getTime() > Date.now() ? initialSlot : null,
  )
  const [day, setDay] = useState(() => istDateKey(validInitial ?? new Date()))
  const [selected, setSelected] = useState<string | null>(validInitial)
  const [notes, setNotes] = useState("")
  const { slots, loading, error: slotError, reload } = useSlots(doctor.id, day)
  const { book, submitting, error, booked, reset } = useBook(() => {
    setSelected(null)
    reload()
  })

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selected) return
    const appt = await book(doctor.id, selected, notes)
    if (appt) {
      setSelected(null)
      setNotes("")
      reload()
      onSuccess?.()
    }
  }

  if (booked) {
    return (
      <Card className="p-6 text-center" data-testid="booking-success">
        <div className="text-4xl mb-4">✓</div>
        <h3 className="text-xl font-bold mb-2">Appointment booked</h3>
        <p className="text-muted-foreground mb-4">
          {doctor.name} — {formatDateTime(booked.slot_start)}
        </p>
        <div className="flex flex-col gap-2">
          <Button asChild>
            <Link href="/dashboard">View in my dashboard</Link>
          </Button>
          <Button variant="outline" onClick={reset}>
            Book another slot
          </Button>
        </div>
      </Card>
    )
  }

  const loginHref = `/login?next=${encodeURIComponent(pathname || "/doctors")}`

  return (
    <Card className="p-6" id="book">
      <h3 className="text-xl font-bold mb-6">Book an Appointment</h3>

      <form onSubmit={handleSubmit} className="space-y-6">
        <SlotPicker
          day={day}
          onDayChange={(d) => {
            setDay(d)
            setSelected(null)
          }}
          slots={slots}
          loading={loading}
          error={slotError}
          selected={selected}
          onSelect={setSelected}
        />

        <div>
          <label className="block text-sm font-medium mb-2">Note for the doctor (optional)</label>
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            maxLength={500}
            placeholder="Reason for the visit (stored encrypted, visible to this doctor)"
            className="w-full px-4 py-2 border border-input rounded-lg focus:outline-none focus:ring-2 focus:ring-primary resize-none"
            rows={3}
          />
        </div>

        <div className="bg-muted p-4 rounded-lg">
          <div className="flex justify-between items-center">
            <span className="font-medium">Consultation fee</span>
            <span className="text-lg font-bold text-primary">{formatINR(doctor.fee_inr)}</span>
          </div>
        </div>

        {error && (
          <p className="text-sm text-red-600" role="alert">
            {error}
          </p>
        )}

        {!user ? (
          <Button asChild className="w-full">
            <Link href={loginHref}>Log in to book</Link>
          </Button>
        ) : user.role !== "patient" ? (
          <p className="text-sm text-slate-500">Only patient accounts can book appointments.</p>
        ) : (
          <Button type="submit" className="w-full" disabled={submitting || !selected} data-testid="confirm-booking">
            {submitting ? "Booking..." : "Confirm Booking"}
          </Button>
        )}
      </form>
    </Card>
  )
}
