import Link from "next/link"
import { Heart } from "lucide-react"

export function Footer() {
    return (
        <footer className="bg-slate-50 text-slate-600 py-12 border-t border-slate-200">
            <div className="container mx-auto px-6 md:px-12 flex flex-col md:flex-row justify-between items-center gap-6">

                {/* Brand */}
                <div className="flex items-center gap-2">
                    <div className="w-8 h-8 flex items-center justify-center bg-[#14532D] rounded-lg">
                        <Heart className="w-4 h-4 text-white" />
                    </div>
                    <span className="text-lg font-bold text-slate-900">MedLink</span>
                </div>

                {/* Links */}
                <div className="flex flex-wrap justify-center gap-8 text-sm font-medium">
                    <Link href="/ai-assistant" className="hover:text-[#14532D] transition-colors">AI Assistant</Link>
                    <Link href="/doctors" className="hover:text-[#14532D] transition-colors">Doctors</Link>
                    <Link href="/privacy" className="hover:text-[#14532D] transition-colors">Privacy</Link>
                    <Link href="/account" className="hover:text-[#14532D] transition-colors">Account</Link>
                </div>

                <p className="text-sm text-slate-400">
                    © {new Date().getFullYear()} MedLink · research prototype
                </p>
            </div>

            <div className="container mx-auto px-6 md:px-12 mt-8 pt-6 border-t border-slate-200 text-xs text-slate-500 space-y-1 text-center md:text-left">
                <p>
                    MedLink is a research prototype, not a medical device, and is not clinically validated. It does not
                    give diagnoses or prescriptions. In an emergency call 112, or 108 for an ambulance.
                </p>
                <p>
                    Health information courtesy of MedlinePlus from the National Library of Medicine (
                    <a href="https://medlineplus.gov/" target="_blank" rel="noopener noreferrer" className="underline hover:text-[#14532D]">
                        MedlinePlus.gov
                    </a>
                    ).
                </p>
                <p>
                    Map data ©{" "}
                    <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer" className="underline hover:text-[#14532D]">
                        OpenStreetMap
                    </a>{" "}
                    contributors. Doctors and clinics shown are fictitious demo data.
                </p>
            </div>
        </footer>
    )
}
