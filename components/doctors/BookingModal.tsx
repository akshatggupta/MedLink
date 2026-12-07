"use client"

import { useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import type { Doctor } from "@/lib/api"
import { formatDateTime, formatINR, istDateKey } from "@/lib/format"
import { useAuth } from "@/lib/auth-context"
import { useSlots } from "@/hooks/use-slots"
import { useBook } from "@/hooks/use-book"
import { SlotPicker } from "@/components/doctors/SlotPicker"

interface BookingModalProps {
  doctor: Pick<Doctor, "id" | "name" | "fee_inr">
  trigger?: React.ReactNode
}

/** B4: same slot source and submit path as BookingForm; no past dates. */
export function BookingModal({ doctor, trigger }: BookingModalProps) {
  const { user } = useAuth()
  const pathname = usePathname()
  const [isOpen, setIsOpen] = useState(false)
  const [day, setDay] = useState(() => istDateKey())
  const [selected, setSelected] = useState<string | null>(null)
  const { slots, loading, error: slotError, reload } = useSlots(isOpen ? doctor.id : null, day)
  const { book, submitting, error, booked, reset } = useBook(() => {
    setSelected(null)
    reload()
  })

  const handleBook = async () => {
    if (!selected) return
    if (await book(doctor.id, selected)) {
      setSelected(null)
      reload()
    }
  }

  const onOpenChange = (open: boolean) => {
    setIsOpen(open)
    if (!open) {
      reset()
      setSelected(null)
    }
  }

  return (
    <Dialog open={isOpen} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>{trigger || <Button>Book Appointment</Button>}</DialogTrigger>
      <DialogContent className="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle>Book with {doctor.name}</DialogTitle>
          <DialogDescription>Consultation fee {formatINR(doctor.fee_inr)}. Times are in IST.</DialogDescription>
        </DialogHeader>

        {booked ? (
          <div className="py-6 text-center space-y-3" data-testid="booking-success">
            <div className="text-4xl">✓</div>
            <p className="font-semibold">Booked for {formatDateTime(booked.slot_start)}</p>
            <Button asChild className="w-full">
              <Link href="/dashboard">View in my dashboard</Link>
            </Button>
          </div>
        ) : (
          <>
            <div className="py-2">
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
            </div>
            {error && (
              <p className="text-sm text-red-600" role="alert">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              {!user ? (
                <Button asChild>
                  <Link href={`/login?next=${encodeURIComponent(pathname || "/doctors")}`}>Log in to book</Link>
                </Button>
              ) : user.role !== "patient" ? (
                <Button disabled>Patients only</Button>
              ) : (
                <Button onClick={handleBook} disabled={!selected || submitting} data-testid="confirm-booking">
                  {submitting ? "Booking..." : "Confirm Booking"}
                </Button>
              )}
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
