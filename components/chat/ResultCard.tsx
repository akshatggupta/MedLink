"use client"

import Link from "next/link"
import { BookOpen, CalendarPlus, CircleHelp, Cpu, Info, MapPin, ShieldAlert, Stethoscope } from "lucide-react"
import type { ChatResponse } from "@/lib/api"
import { cn } from "@/lib/utils"
import { formatDateTime, formatDistance, formatPercent } from "@/lib/format"
import { FALLBACK_DISCLAIMER, providerCaption } from "@/lib/safety"
import { EmergencyBanner } from "@/components/safety/Notices"

const URGENCY_STYLE: Record<string, { label: string; cls: string }> = {
  emergency: { label: "Emergency", cls: "bg-red-100 text-red-800 border-red-200" },
  urgent: { label: "See a doctor soon", cls: "bg-orange-100 text-orange-800 border-orange-200" },
  routine: { label: "Routine appointment", cls: "bg-sky-100 text-sky-800 border-sky-200" },
  self_care: { label: "Self-care may be enough", cls: "bg-green-100 text-green-800 border-green-200" },
}

interface ResultCardProps {
  data: ChatResponse
  /** Called with the user's Yes / No answer to the follow-up question. */
  onFollowUp?: (answer: boolean, symptom: string) => void
  followUpDisabled?: boolean
  compact?: boolean
}

/** Structured rendering of one ChatResponse (Fig. 5 flow: result → doctors → book). */
export function ResultCard({ data, onFollowUp, followUpDisabled, compact }: ResultCardProps) {
  const disclaimer = data.disclaimer || FALLBACK_DISCLAIMER
  const isEmergency = data.urgency === "emergency"
  const replyText = stripDisclaimer(data.reply, disclaimer)
  const urgency = data.urgency ? URGENCY_STYLE[data.urgency] : null

  return (
    <div className="space-y-3 text-sm" data-testid="result-card" data-status={data.status}>
      {isEmergency && <EmergencyBanner />}

      {data.status === "out_of_scope" && (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-slate-700" data-testid="state-out-of-scope">
          <div className="flex items-center gap-2 font-semibold text-slate-900 mb-1">
            <CircleHelp className="w-4 h-4" /> Outside what MedLink can help with
          </div>
          <p className="whitespace-pre-line">{replyText}</p>
        </div>
      )}

      {data.status === "insufficient_evidence" && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900" data-testid="state-insufficient">
          <div className="flex items-center gap-2 font-semibold mb-1">
            <Info className="w-4 h-4" /> Not enough reliable information
          </div>
          <p className="whitespace-pre-line">{replyText}</p>
        </div>
      )}

      {data.symptoms.length > 0 && (
        <section>
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1.5">Symptoms recognised</h4>
          <div className="flex flex-wrap gap-1.5">
            {data.symptoms.map((s) => (
              <span
                key={`${s.name}-${s.matched_from}`}
                title={`matched with similarity ${s.score.toFixed(2)}`}
                className="inline-flex flex-col rounded-lg bg-cyan-50 border border-cyan-100 px-2.5 py-1"
              >
                <span className="font-medium text-cyan-900">{s.name}</span>
                <span className="text-[11px] text-cyan-700">from “{s.matched_from}”</span>
              </span>
            ))}
          </div>
          {data.all_symptoms_in_session.length > data.symptoms.length && (
            <p className="text-xs text-slate-500 mt-1.5">
              All symptoms so far: {data.all_symptoms_in_session.join(", ")}
            </p>
          )}
        </section>
      )}

      {data.predictions.length > 0 && (
        <section className="rounded-xl border border-slate-100 bg-white p-3" data-testid="predictions">
          <h4 className="text-sm font-semibold text-slate-900 mb-2">Possible conditions — not a diagnosis</h4>
          <ol className="space-y-2">
            {data.predictions.slice(0, 5).map((p) => (
              <li key={p.disease}>
                <div className="flex justify-between gap-2 text-xs mb-0.5">
                  <span className="text-slate-800 capitalize">{p.disease}</span>
                  <span className="text-slate-500 tabular-nums">{formatPercent(p.probability)}</span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-green-500 to-cyan-500"
                    style={{ width: `${Math.max(2, Math.min(100, p.probability * 100))}%` }}
                  />
                </div>
              </li>
            ))}
          </ol>
          <p className="text-[11px] text-slate-500 mt-2">
            Ranked by a trained classifier (XGBoost) from the symptoms above. The explanation text never changes this ranking.
          </p>
        </section>
      )}

      {data.status === "ok" && replyText && (
        <section className="rounded-xl bg-white border border-slate-100 p-3">
          <p className="whitespace-pre-line text-slate-700 leading-relaxed">{replyText}</p>
        </section>
      )}

      {(urgency || data.status !== "out_of_scope") && (
        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          {urgency && !isEmergency && (
            <span className={cn("rounded-full border px-2 py-0.5 font-medium", urgency.cls)}>{urgency.label}</span>
          )}
          <span
            className="inline-flex items-center gap-1 rounded-full bg-slate-100 text-slate-600 px-2 py-0.5"
            data-testid="model-label"
            data-provider={data.llm_provider}
            title={`llm_provider: ${data.llm_provider || "template"}`}
          >
            <Cpu className="w-3 h-3" /> {providerCaption(data.llm_provider)}
          </span>
        </div>
      )}

      {data.sources.length > 0 && (
        <section>
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1">Sources</h4>
          <ul className="space-y-1">
            {data.sources.map((s) => (
              <li key={s.url + s.title} className="flex items-start gap-1.5">
                <BookOpen className="w-3.5 h-3.5 text-slate-400 mt-0.5 shrink-0" />
                <a href={s.url} target="_blank" rel="noopener noreferrer" className="text-green-700 hover:underline">
                  {s.title}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      {data.follow_up && onFollowUp && (
        <section className="rounded-xl border border-cyan-200 bg-cyan-50 p-3" data-testid="follow-up">
          <p className="font-medium text-cyan-900 mb-2">{data.follow_up.question}</p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={followUpDisabled}
              onClick={() => onFollowUp(true, data.follow_up!.symptom)}
              className="px-4 py-1.5 rounded-full bg-green-600 text-white text-sm font-medium disabled:opacity-50"
            >
              Yes
            </button>
            <button
              type="button"
              disabled={followUpDisabled}
              onClick={() => onFollowUp(false, data.follow_up!.symptom)}
              className="px-4 py-1.5 rounded-full bg-white border border-slate-200 text-slate-700 text-sm font-medium disabled:opacity-50"
            >
              No
            </button>
          </div>
        </section>
      )}

      {data.specialty && (
        <section className="rounded-xl border border-green-100 bg-green-50/60 p-3" data-testid="recommended">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <p className="font-semibold text-green-900 flex items-center gap-1.5">
              <Stethoscope className="w-4 h-4" /> Recommended: {data.specialty}
            </p>
            <Link
              href={`/doctors?specialty=${encodeURIComponent(data.specialty)}`}
              className="text-xs text-green-700 hover:underline"
            >
              See all {data.specialty} doctors →
            </Link>
          </div>
          {data.recommended_doctors.length > 0 ? (
            <div className={cn("grid gap-2", compact ? "grid-cols-1" : "grid-cols-1 sm:grid-cols-3")}>
              {data.recommended_doctors.slice(0, 3).map((d) => {
                const dist = formatDistance(d.distance_km)
                const href = `/doctor/${encodeURIComponent(d.id)}${d.next_slot ? `?slot=${encodeURIComponent(d.next_slot)}` : ""}#book`
                return (
                  <div key={d.id} className="rounded-lg bg-white border border-slate-100 p-2.5 flex flex-col gap-1">
                    <p className="font-semibold text-slate-900 leading-tight">{d.name}</p>
                    <p className="text-xs text-slate-500">{d.specialty}</p>
                    {dist && (
                      <p className="text-xs text-slate-500 flex items-center gap-1">
                        <MapPin className="w-3 h-3" /> {dist} away
                      </p>
                    )}
                    {d.next_slot && <p className="text-xs text-slate-500">Next: {formatDateTime(d.next_slot)}</p>}
                    <Link
                      href={href}
                      data-testid="book-recommended"
                      className="mt-1 inline-flex items-center justify-center gap-1 rounded-lg bg-[#22C55E] hover:bg-[#16A34A] text-white text-xs font-semibold py-1.5"
                    >
                      <CalendarPlus className="w-3.5 h-3.5" /> Book
                    </Link>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="text-xs text-slate-600">No doctors of this specialty found nearby yet.</p>
          )}
        </section>
      )}

      <p
        className="flex items-start gap-1.5 text-[11px] text-slate-500 border-t border-slate-100 pt-2"
        data-testid="disclaimer"
      >
        <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-px" />
        {disclaimer}
      </p>
    </div>
  )
}

/** The reply ends with the disclaimer; we show the disclaimer separately, so drop the duplicate. */
function stripDisclaimer(reply: string, disclaimer: string): string {
  const r = reply.trim()
  if (disclaimer && r.endsWith(disclaimer)) return r.slice(0, -disclaimer.length).trim()
  return r
}
