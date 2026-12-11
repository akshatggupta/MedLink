"use client"

import { useState } from "react"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { SlotPicker } from "@/components/doctors/SlotPicker"
import { useSlots } from "@/hooks/use-slots"
import { api, ApiError, type Appointment } from "@/lib/api"
import { formatDateTime, istDateKey } from "@/lib/format"

interface Props {
  appointment: Appointment | null
  onClose: () => void
  onDone: () => void
}

export function RescheduleDialog({ appointment, onClose, onDone }: Props) {
  const [day, setDay] = useState(() => istDateKey())
  const [selected, setSelected] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { slots, loading, error: slotError, reload } = useSlots(appointment?.doctor_id ?? null, day)

  const submit = async () => {
    if (!appointment || !selected) return
    setSubmitting(true)
    setError(null)
    try {
      await api.rescheduleAppointment(appointment.id, selected)
      setSelected(null)
      onDone()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setError("Sorry, that slot was just taken. The list has been refreshed — please pick another time.")
        setSelected(null)
        reload()
      } else setError(e instanceof ApiError ? e.message : "Could not reschedule.")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={!!appointment} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle>Reschedule with {appointment?.doctor?.name ?? "your doctor"}</DialogTitle>
          {appointment && (
            <DialogDescription>Currently {formatDateTime(appointment.slot_start)}. Pick a new time (IST).</DialogDescription>
          )}
        </DialogHeader>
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
        {error && (
          <p className="text-sm text-red-600" role="alert">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button onClick={submit} disabled={!selected || submitting}>
            {submitting ? "Saving…" : "Confirm new time"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
