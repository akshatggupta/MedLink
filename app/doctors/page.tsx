"use client"

import { Suspense, useEffect, useState } from "react"
import dynamic from "next/dynamic"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { DoctorCard } from "@/components/doctors/DoctorCard"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { List, LocateFixed, Map as MapIcon, Search } from "lucide-react"
import { api, ApiError, type Doctor, type Specialty } from "@/lib/api"
import { cn } from "@/lib/utils"

const DoctorMap = dynamic(() => import("@/components/doctors/DoctorMap"), {
  ssr: false,
  loading: () => <div className="h-[520px] rounded-2xl bg-slate-100 animate-pulse" />,
})

// City fallback when geolocation is unavailable or refused (approximate city centres).
const CITIES: { name: string; lat: number; lng: number }[] = [
  { name: "Delhi", lat: 28.6139, lng: 77.209 },
  { name: "Ghaziabad", lat: 28.6692, lng: 77.4538 },
  { name: "Noida", lat: 28.5355, lng: 77.391 },
  { name: "Gurugram", lat: 28.4595, lng: 77.0266 },
  { name: "Faridabad", lat: 28.4089, lng: 77.3178 },
]

type Origin = { lat: number; lng: number; label: string } | null

function DoctorsInner() {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const specialty = params.get("specialty")

  const [specialties, setSpecialties] = useState<Specialty[]>([])
  const [searchInput, setSearchInput] = useState(params.get("q") ?? "")
  const [query, setQuery] = useState(params.get("q") ?? "")
  const [origin, setOrigin] = useState<Origin>(null)
  const [geoNote, setGeoNote] = useState<string | null>(null)
  const [view, setView] = useState<"list" | "map">(params.get("view") === "map" ? "map" : "list")
  const [requested, setRequested] = useState<{ filters: string; page: number }>({ filters: "", page: 1 })
  const [version, setVersion] = useState(0)
  const [result, setResult] = useState<{
    reqKey: string
    filters: string
    doctors: Doctor[]
    total: number | null
    error: string | null
  } | null>(null)

  useEffect(() => {
    api.specialties().then(setSpecialties).catch(() => setSpecialties([]))
  }, [])

  // debounce the search box
  useEffect(() => {
    const t = setTimeout(() => setQuery(searchInput.trim()), 300)
    return () => clearTimeout(t)
  }, [searchInput])

  // Changing any filter starts again at page 1 (derived, no state reset needed).
  const filters = JSON.stringify([specialty, query, origin?.lat, origin?.lng])
  const page = requested.filters === filters ? requested.page : 1
  const reqKey = `${filters}|${page}|${version}`

  useEffect(() => {
    let alive = true
    api
      .doctors({
        specialty: specialty ?? undefined,
        q: query || undefined,
        lat: origin?.lat,
        lng: origin?.lng,
        page,
      })
      .then((res) => {
        if (!alive) return
        setResult((prev) => ({
          reqKey,
          filters,
          doctors: page > 1 && prev?.filters === filters ? [...prev.doctors, ...res.items] : res.items,
          total: res.total,
          error: null,
        }))
      })
      .catch((e) => {
        if (!alive) return
        setResult((prev) => ({
          reqKey,
          filters,
          doctors: page > 1 && prev?.filters === filters ? prev.doctors : [],
          total: prev?.total ?? null,
          error: e instanceof ApiError ? e.message : "Could not load doctors.",
        }))
      })
    return () => {
      alive = false
    }
  }, [reqKey, filters, page, specialty, query, origin])

  const loading = result?.reqKey !== reqKey
  const doctors = result && result.filters === filters ? result.doctors : []
  const total = result?.total ?? null
  const error = result?.reqKey === reqKey ? result.error : null
  const retry = () => setVersion((v) => v + 1)
  const loadMore = () => setRequested({ filters, page: page + 1 })

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(params.toString())
    if (value) next.set(key, value)
    else next.delete(key)
    const s = next.toString()
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false })
  }

  const nearMe = () => {
    if (!("geolocation" in navigator)) {
      setGeoNote("Location is not available in this browser — choose your city instead.")
      return
    }
    setGeoNote("Asking for your location…")
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setOrigin({ lat: pos.coords.latitude, lng: pos.coords.longitude, label: "your location" })
        setGeoNote("Sorted by distance from your location (not stored).")
      },
      () => setGeoNote("Location permission denied — choose your city instead."),
      { timeout: 10000, maximumAge: 300000 },
    )
  }

  const chooseCity = (name: string) => {
    const c = CITIES.find((x) => x.name === name)
    if (!c) {
      setOrigin(null)
      setGeoNote(null)
      return
    }
    setOrigin({ lat: c.lat, lng: c.lng, label: c.name })
    setGeoNote(`Sorted by distance from ${c.name} centre.`)
  }

  const hasMore = total !== null ? doctors.length < total : false

  return (
    <div className="min-h-screen bg-slate-50 pb-20">
      {/* Header */}
      <div className="bg-white border-b border-slate-200 pt-24 pb-8 px-4 sm:px-6 lg:px-8">
        <div className="container mx-auto max-w-6xl">
          <h1 className="text-3xl font-bold text-slate-900 mb-6">Find a Specialist</h1>

          <div className="flex flex-col md:flex-row gap-4">
            <div className="relative flex-grow">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 w-5 h-5" />
              <Input
                placeholder="Search by doctor, clinic or area..."
                className="pl-10 h-12 text-lg"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
              />
            </div>
            <Button variant="outline" className="h-12 px-6 gap-2" onClick={nearMe}>
              <LocateFixed className="w-4 h-4" />
              Near me
            </Button>
            <select
              aria-label="City"
              value={origin && origin.label !== "your location" ? origin.label : ""}
              onChange={(e) => chooseCity(e.target.value)}
              className="h-12 px-4 border border-input rounded-md bg-white text-sm"
            >
              <option value="">Any city</option>
              {CITIES.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
            <div className="flex rounded-md border border-input overflow-hidden h-12" role="group" aria-label="View">
              <button
                type="button"
                onClick={() => {
                  setView("list")
                  setParam("view", null)
                }}
                className={cn("px-4 flex items-center gap-2 text-sm", view === "list" ? "bg-green-600 text-white" : "bg-white")}
              >
                <List className="w-4 h-4" /> List
              </button>
              <button
                type="button"
                onClick={() => {
                  setView("map")
                  setParam("view", "map")
                }}
                className={cn("px-4 flex items-center gap-2 text-sm", view === "map" ? "bg-green-600 text-white" : "bg-white")}
              >
                <MapIcon className="w-4 h-4" /> Map
              </button>
            </div>
          </div>
          {geoNote && <p className="text-xs text-slate-500 mt-2">{geoNote}</p>}

          {/* Specialty Tags */}
          <div className="flex gap-2 mt-6 overflow-x-auto pb-2 scrollbar-hide">
            <button
              onClick={() => setParam("specialty", null)}
              className={`px-4 py-2 rounded-full text-sm font-medium whitespace-nowrap transition-colors ${
                !specialty ? "bg-green-600 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"
              }`}
            >
              All Specialties
            </button>
            {specialty && !specialties.some((s) => s.name === specialty) && (
              <button className="px-4 py-2 rounded-full text-sm font-medium whitespace-nowrap bg-green-600 text-white">
                {specialty}
              </button>
            )}
            {specialties.map((s) => (
              <button
                key={s.id}
                onClick={() => setParam("specialty", s.name)}
                className={`px-4 py-2 rounded-full text-sm font-medium whitespace-nowrap transition-colors ${
                  specialty === s.name ? "bg-green-600 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                }`}
              >
                {s.name}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Results */}
      <div className="container mx-auto max-w-6xl px-4 sm:px-6 lg:px-8 py-8">
        {error && (
          <div className="mb-6 rounded-xl border border-red-200 bg-red-50 text-red-800 p-4 text-sm" role="alert">
            {error}{" "}
            <button className="underline" onClick={retry}>
              Try again
            </button>
          </div>
        )}

        {view === "map" ? (
          <DoctorMap doctors={doctors} center={origin} />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
            {doctors.map((doctor, index) => (
              <DoctorCard key={doctor.id} doctor={doctor} index={index} />
            ))}
          </div>
        )}

        {loading && <p className="text-center text-slate-500 py-8">Loading doctors…</p>}

        {!loading && hasMore && (
          <div className="text-center mt-8">
            <Button variant="outline" onClick={loadMore}>
              Load more
            </Button>
          </div>
        )}

        {!loading && !error && doctors.length === 0 && (
          <div className="text-center py-20">
            <p className="text-slate-500 text-lg">No doctors found matching your criteria.</p>
            <Button
              variant="link"
              onClick={() => {
                setSearchInput("")
                setParam("specialty", null)
              }}
              className="mt-2 text-green-600"
            >
              Clear all filters
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}

export default function DoctorsPage() {
  return (
    <Suspense fallback={<div className="min-h-screen pt-24 text-center text-slate-500">Loading…</div>}>
      <DoctorsInner />
    </Suspense>
  )
}
