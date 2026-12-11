"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { Star, MapPin, Clock, IndianRupee, Navigation } from "lucide-react";
import type { Doctor } from "@/lib/api";
import { formatDistance, formatINR } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { BookingModal } from "./BookingModal";

interface DoctorCardProps {
  doctor: Doctor;
  index?: number;
}

export function DoctorCard({ doctor, index = 0 }: DoctorCardProps) {
  const distance = formatDistance(doctor.distance_km);
  const place = [doctor.clinic_name, doctor.city].filter(Boolean).join(", ");
  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true }}
      transition={{ delay: Math.min(index, 8) * 0.05, duration: 0.4 }}
      className="bg-white rounded-2xl overflow-hidden border border-slate-100 hover:shadow-lg transition-all duration-300 group"
      data-testid="doctor-card"
    >
      <Link href={`/doctor/${encodeURIComponent(doctor.id)}`} className="block relative h-40 overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-t from-black/60 to-transparent z-10" />
        <div className="w-full h-full bg-gradient-to-br from-blue-100 to-cyan-100" />

        <div className="absolute bottom-4 left-4 z-20 text-white">
          {doctor.rating !== null && doctor.rating !== undefined && (
            <div className="flex items-center gap-1 text-yellow-400 mb-1">
              <Star className="w-4 h-4 fill-current" />
              <span className="text-sm font-medium">{doctor.rating.toFixed(1)}</span>
            </div>
          )}
          <h3 className="text-lg font-bold">{doctor.name}</h3>
          <p className="text-sm text-white/90">{doctor.specialty}</p>
        </div>
      </Link>

      <div className="p-4 space-y-4">
        <div className="space-y-2 text-sm text-slate-600">
          {place && (
            <div className="flex items-center gap-2">
              <MapPin className="w-4 h-4 text-slate-400 shrink-0" />
              {place}
            </div>
          )}
          {distance && (
            <div className="flex items-center gap-2">
              <Navigation className="w-4 h-4 text-slate-400" />
              {distance} away
            </div>
          )}
          {doctor.experience_years != null && (
            <div className="flex items-center gap-2">
              <Clock className="w-4 h-4 text-slate-400" />
              {doctor.experience_years} years experience
            </div>
          )}
          <div className="flex items-center gap-2">
            <IndianRupee className="w-4 h-4 text-slate-400" />
            {formatINR(doctor.fee_inr)} / consultation
          </div>
        </div>

        <div className="pt-4 border-t border-slate-100 flex gap-2">
          <Button asChild variant="outline" className="rounded-xl py-3">
            <Link href={`/doctor/${encodeURIComponent(doctor.id)}`}>Profile</Link>
          </Button>
          <BookingModal
            doctor={doctor}
            trigger={
              <Button className="flex-1 bg-[#22C55E] hover:bg-[#16A34A] text-white font-semibold tracking-wide py-3 rounded-xl shadow-lg shadow-green-500/30 transition-all duration-300 hover:shadow-green-600/40 hover:-translate-y-px active:scale-[0.98]">
                Book Appointment
              </Button>
            }
          />
        </div>
      </div>
    </motion.div>
  );
}
