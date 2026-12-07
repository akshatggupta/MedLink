import type { ReactNode } from "react"
import Link from "next/link"
import { notFound } from "next/navigation"
import { MapPin, Clock, Award, IndianRupee, Languages, Building2 } from "lucide-react"
import { BookingForm } from "@/components/booking-form"
import { Card } from "@/components/ui/card"
import { api, ApiError, type Doctor } from "@/lib/api"
import { formatINR } from "@/lib/format"

// B7: server component. On the server lib/api uses the absolute BACKEND_URL; the BookingForm
// (client) uses the relative /api/v1 path through the Next.js rewrite.
export const dynamic = "force-dynamic"

interface DoctorPageProps {
  params: Promise<{ id: string }>
  searchParams: Promise<{ slot?: string | string[] }>
}

export default async function DoctorPage({ params, searchParams }: DoctorPageProps) {
  const { id } = await params
  const { slot } = await searchParams

  let doctor: Doctor
  try {
    doctor = await api.doctor(id)
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 422)) notFound()
    return (
      <main className="min-h-screen bg-muted/50 pt-28 px-4">
        <Card className="max-w-xl mx-auto p-8 text-center">
          <h1 className="text-xl font-bold mb-2">Doctor details are unavailable</h1>
          <p className="text-muted-foreground mb-4">
            {e instanceof ApiError ? e.message : "The server could not be reached."} Please try again shortly.
          </p>
          <Link href="/doctors" className="text-green-700 underline">
            Back to all doctors
          </Link>
        </Card>
      </main>
    )
  }

  const initialSlot = typeof slot === "string" ? slot : null

  return (
    <main className="min-h-screen bg-muted/50 pt-24">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          {/* Doctor Info */}
          <div className="lg:col-span-2">
            <Card className="overflow-hidden mb-6">
              <div className="flex flex-col md:flex-row gap-6 p-6">
                <div className="flex-shrink-0">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={doctor.image_url || "/placeholder-user.jpg"}
                    alt={doctor.name}
                    className="w-48 h-48 rounded-lg object-cover bg-slate-100"
                  />
                </div>

                <div className="flex-1">
                  <h1 className="text-3xl font-bold mb-2">{doctor.name}</h1>
                  <p className="text-lg text-primary font-semibold mb-1">{doctor.specialty}</p>
                  {doctor.qualifications && <p className="text-sm text-muted-foreground mb-4">{doctor.qualifications}</p>}

                  {doctor.rating != null && (
                    <div className="flex items-center gap-2 mb-6">
                      <span className="text-yellow-500 text-xl">★</span>
                      <span className="text-2xl font-bold">{doctor.rating.toFixed(1)}</span>
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-4">
                    {doctor.experience_years != null && (
                      <Info icon={<Award className="text-primary mt-1" size={20} />} label="Experience">
                        {doctor.experience_years} years
                      </Info>
                    )}
                    {doctor.clinic_name && (
                      <Info icon={<Building2 className="text-primary mt-1" size={20} />} label="Clinic">
                        {doctor.clinic_name}
                      </Info>
                    )}
                    {(doctor.address || doctor.city) && (
                      <Info icon={<MapPin className="text-primary mt-1" size={20} />} label="Location">
                        {[doctor.address, doctor.city].filter(Boolean).join(", ")}
                      </Info>
                    )}
                    <Info icon={<IndianRupee className="text-primary mt-1" size={20} />} label="Consultation Fee">
                      {formatINR(doctor.fee_inr)}
                    </Info>
                    {doctor.languages && doctor.languages.length > 0 && (
                      <Info icon={<Languages className="text-primary mt-1" size={20} />} label="Languages">
                        {doctor.languages.join(", ")}
                      </Info>
                    )}
                    <Info icon={<Clock className="text-primary mt-1" size={20} />} label="Times">
                      Shown in IST
                    </Info>
                  </div>
                </div>
              </div>
            </Card>

            {doctor.bio && (
              <Card className="p-6 mb-6">
                <h2 className="text-xl font-bold mb-4">About</h2>
                <p className="text-muted-foreground leading-relaxed">{doctor.bio}</p>
              </Card>
            )}
            <p className="text-xs text-muted-foreground">
              Demo data: doctors and clinics in this prototype are fictitious.
            </p>
          </div>

          {/* Booking Sidebar */}
          <div className="lg:col-span-1">
            <div className="sticky top-24">
              <BookingForm doctor={doctor} initialSlot={initialSlot} />
            </div>
          </div>
        </div>
      </div>
    </main>
  )
}

function Info({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      {icon}
      <div>
        <p className="text-sm text-muted-foreground">{label}</p>
        <p className="font-semibold">{children}</p>
      </div>
    </div>
  )
}
