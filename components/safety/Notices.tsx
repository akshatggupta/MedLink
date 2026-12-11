import { AlertTriangle, FlaskConical, Phone } from "lucide-react"
import { cn } from "@/lib/utils"
import { EMERGENCY_NUMBERS } from "@/lib/format"
import { PROTOTYPE_NOTICE } from "@/lib/safety"

/** P7.5: visible, permanent research-prototype notice. */
export function PrototypeNotice({ className }: { className?: string }) {
  return (
    <div
      role="note"
      data-testid="prototype-notice"
      className={cn(
        "flex items-start gap-2 bg-amber-50 border-b border-amber-200 text-amber-900 text-xs px-4 py-2",
        className,
      )}
    >
      <FlaskConical className="w-4 h-4 shrink-0 mt-0.5" />
      <p>{PROTOTYPE_NOTICE}</p>
    </div>
  )
}

/** Red emergency banner with Indian emergency numbers (D10). */
export function EmergencyBanner({ className }: { className?: string }) {
  return (
    <div
      role="alert"
      data-testid="emergency-banner"
      className={cn("rounded-xl bg-red-600 text-white p-4 shadow-lg shadow-red-500/30", className)}
    >
      <div className="flex items-start gap-3">
        <AlertTriangle className="w-6 h-6 shrink-0" />
        <div className="space-y-2">
          <p className="font-bold">This may be a medical emergency. Get help now.</p>
          <p className="text-sm text-red-50">
            Go to the nearest hospital, or call {EMERGENCY_NUMBERS.emergency} (emergency) or{" "}
            {EMERGENCY_NUMBERS.ambulance} (ambulance).
          </p>
          <div className="flex flex-wrap gap-2 pt-1">
            <a
              href={`tel:${EMERGENCY_NUMBERS.emergency}`}
              className="inline-flex items-center gap-1 bg-white text-red-700 font-semibold text-sm px-3 py-1.5 rounded-full"
            >
              <Phone className="w-4 h-4" /> Call {EMERGENCY_NUMBERS.emergency}
            </a>
            <a
              href={`tel:${EMERGENCY_NUMBERS.ambulance}`}
              className="inline-flex items-center gap-1 bg-white text-red-700 font-semibold text-sm px-3 py-1.5 rounded-full"
            >
              <Phone className="w-4 h-4" /> Ambulance {EMERGENCY_NUMBERS.ambulance}
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}
