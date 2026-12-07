"use client"

import { useCallback, useEffect, useState } from "react"
import { api, ApiError, type Slot } from "@/lib/api"
import { addDays, istMidnight } from "@/lib/format"

interface Loaded {
  key: string
  slots: Slot[]
  error: string | null
}

/** Open slots of one doctor for one IST day (`GET /doctors/{id}/slots?from=&to=`), future only. */
export function useSlots(doctorId: string | null, dayKey: string | null) {
  const [version, setVersion] = useState(0)
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const reload = useCallback(() => setVersion((v) => v + 1), [])

  const key = doctorId && dayKey ? `${doctorId}|${dayKey}|${version}` : null

  useEffect(() => {
    if (!key || !doctorId || !dayKey) return
    const ctrl = new AbortController()
    api
      .slots(doctorId, istMidnight(dayKey), istMidnight(addDays(dayKey, 1)), ctrl.signal)
      .then((list) => {
        const now = Date.now()
        setLoaded({ key, slots: list.filter((s) => new Date(s.start).getTime() > now), error: null })
      })
      .catch((e) => {
        if (e instanceof DOMException && e.name === "AbortError") return
        setLoaded({ key, slots: [], error: e instanceof ApiError ? e.message : "Could not load slots." })
      })
    return () => ctrl.abort()
  }, [key, doctorId, dayKey])

  const current = key && loaded?.key === key ? loaded : null
  return {
    slots: current?.slots ?? [],
    loading: !!key && !current,
    error: current?.error ?? null,
    reload,
  }
}
