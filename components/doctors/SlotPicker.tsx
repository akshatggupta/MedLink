"use client"

import { useMemo } from "react"
import { cn } from "@/lib/utils"
import { addDays, formatDayKey, formatTime, istDateKey } from "@/lib/format"
import type { Slot } from "@/lib/api"

const DAYS_AHEAD = 14

/** Upcoming day keys starting today (IST). Past dates are never offered (B4). */
export function upcomingDays(n = DAYS_AHEAD): string[] {
  const today = istDateKey()
  return Array.from({ length: n }, (_, i) => addDays(today, i))
}

interface SlotPickerProps {
  day: string
  onDayChange: (day: string) => void
  slots: Slot[]
  loading: boolean
  error: string | null
  selected: string | null
  onSelect: (start: string) => void
}

export function SlotPicker({ day, onDayChange, slots, loading, error, selected, onSelect }: SlotPickerProps) {
  const days = useMemo(() => upcomingDays(), [])
  return (
    <div className="space-y-4">
      <div>
        <label className="block text-sm font-medium mb-2">Select date</label>
        <div className="flex gap-2 overflow-x-auto pb-1" role="listbox" aria-label="Date">
          {days.map((d) => (
            <button
              key={d}
              type="button"
              role="option"
              aria-selected={d === day}
              onClick={() => onDayChange(d)}
              className={cn(
                "px-3 py-2 rounded-lg text-xs font-medium whitespace-nowrap border transition",
                d === day ? "bg-green-600 text-white border-green-600" : "bg-white border-slate-200 hover:border-green-400",
              )}
            >
              {formatDayKey(d)}
            </button>
          ))}
        </div>
      </div>

      <div>
        <label className="block text-sm font-medium mb-2">Select time (IST)</label>
        {loading ? (
          <p className="text-sm text-slate-500">Loading open slots…</p>
        ) : error ? (
          <p className="text-sm text-red-600">{error}</p>
        ) : slots.length === 0 ? (
          <p className="text-sm text-slate-500">No open slots on this day. Try another date.</p>
        ) : (
          <div className="grid grid-cols-3 gap-2" data-testid="slots">
            {slots.map((s) => (
              <button
                key={s.start}
                type="button"
                onClick={() => onSelect(s.start)}
                className={cn(
                  "px-2 py-2 rounded-lg text-sm font-medium transition border",
                  selected === s.start
                    ? "bg-primary text-primary-foreground border-primary"
                    : "bg-muted hover:bg-muted/80 border-input",
                )}
              >
                {formatTime(s.start)}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
