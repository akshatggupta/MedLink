import type { Metadata } from "next"
import { Card } from "@/components/ui/card"
import { PrivacyNoticeFull } from "@/components/privacy/PrivacyNotice"

export const metadata: Metadata = { title: "Privacy notice · MedLink" }

export default function PrivacyPage() {
  return (
    <main className="min-h-screen bg-slate-50 pt-24 pb-20 px-4 sm:px-6 lg:px-8">
      <div className="container mx-auto max-w-3xl">
        <h1 className="text-3xl font-bold text-slate-900 mb-6">Privacy notice</h1>
        <Card className="p-6">
          <PrivacyNoticeFull />
        </Card>
      </div>
    </main>
  )
}
