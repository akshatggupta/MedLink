"use client"

/**
 * Leaflet + OpenStreetMap map of doctors (P6.11). Import this only through
 * `dynamic(() => import("./DoctorMap"), { ssr: false })` — Leaflet needs `window`.
 * CircleMarkers are used instead of image markers, so no icon assets are needed.
 */

import "leaflet/dist/leaflet.css"
import { useEffect } from "react"
import Link from "next/link"
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet"
import type { LatLngBoundsExpression, LatLngExpression } from "leaflet"
import type { Doctor } from "@/lib/api"
import { formatDistance } from "@/lib/format"

interface DoctorMapProps {
  doctors: Doctor[]
  center?: { lat: number; lng: number } | null
}

// Fallback view: Delhi NCR, where the (fictitious) seed clinics are.
const NCR: LatLngExpression = [28.6139, 77.209]

function FitBounds({ points, center }: { points: [number, number][]; center?: { lat: number; lng: number } | null }) {
  const map = useMap()
  useEffect(() => {
    const all: [number, number][] = center ? [...points, [center.lat, center.lng]] : points
    if (all.length === 1) map.setView(all[0], 13)
    else if (all.length > 1) map.fitBounds(all as LatLngBoundsExpression, { padding: [30, 30], maxZoom: 14 })
  }, [map, points, center])
  return null
}

export default function DoctorMap({ doctors, center }: DoctorMapProps) {
  const located = doctors.filter((d) => typeof d.lat === "number" && typeof d.lng === "number")
  const points = located.map((d) => [d.lat as number, d.lng as number] as [number, number])

  return (
    <div className="space-y-2">
      <div className="h-[520px] w-full rounded-2xl overflow-hidden border border-slate-200 relative z-0" data-testid="doctor-map">
        <MapContainer center={center ? [center.lat, center.lng] : NCR} zoom={11} scrollWheelZoom className="h-full w-full">
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            maxZoom={19}
          />
          <FitBounds points={points} center={center} />
          {center && (
            <CircleMarker
              center={[center.lat, center.lng]}
              radius={7}
              pathOptions={{ color: "#2563eb", fillColor: "#3b82f6", fillOpacity: 0.9 }}
            >
              <Popup>Your location</Popup>
            </CircleMarker>
          )}
          {located.map((d) => {
            const dist = formatDistance(d.distance_km)
            return (
              <CircleMarker
                key={d.id}
                center={[d.lat as number, d.lng as number]}
                radius={9}
                pathOptions={{ color: "#15803d", fillColor: "#22c55e", fillOpacity: 0.85 }}
              >
                <Popup>
                  <div className="space-y-1 text-sm min-w-[160px]">
                    <p className="font-semibold">{d.name}</p>
                    <p className="text-slate-600">{d.specialty}</p>
                    {d.clinic_name && <p className="text-slate-500 text-xs">{d.clinic_name}</p>}
                    {dist && <p className="text-slate-500 text-xs">{dist} away</p>}
                    <Link href={`/doctor/${encodeURIComponent(d.id)}#book`} className="text-green-700 font-semibold">
                      Book →
                    </Link>
                  </div>
                </Popup>
              </CircleMarker>
            )
          })}
        </MapContainer>
      </div>
      {located.length < doctors.length && (
        <p className="text-xs text-slate-500">
          {doctors.length - located.length} doctor(s) have no map location and are shown in the list only.
        </p>
      )}
    </div>
  )
}
