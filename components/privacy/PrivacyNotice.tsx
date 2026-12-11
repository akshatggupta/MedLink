import Link from "next/link"
import { PRIVACY_NOTICE_VERSION } from "@/lib/safety"

/**
 * Plain-language privacy notice (P7.9 / P7.12, DPDP Act 2023). Shown in full on /privacy and on
 * the account page; the short form is shown next to the sign-up consent checkbox.
 */

export function PrivacyNoticeShort() {
  return (
    <div className="text-xs text-slate-600 space-y-1.5 bg-slate-50 border border-slate-200 rounded-lg p-3">
      <p>
        We store your name, email, a hashed password, your role and your appointments. Appointment notes and
        phone numbers are encrypted. Chat messages are <strong>not</strong> stored on our server.
      </p>
      <p>
        <strong>Where your chat text goes:</strong> when this server runs with <code>LLM_PROVIDER=groq</code>, the
        text you type in the health assistant is sent to Groq, Inc. (a third-party AI service) to pick out symptoms
        and write the explanation. With the BioMedLM option it stays on the project&apos;s own server.
      </p>
      <p>
        You can export or delete your data at any time from your account page.{" "}
        <Link href="/privacy" target="_blank" className="text-green-700 underline">
          Read the full privacy notice
        </Link>
        .
      </p>
    </div>
  )
}

export function PrivacyNoticeFull() {
  return (
    <div className="space-y-6 text-slate-700 leading-relaxed text-sm">
      <p className="text-xs text-slate-500">Notice version {PRIVACY_NOTICE_VERSION}</p>

      <section>
        <h3 className="font-semibold text-slate-900 mb-1">What MedLink is</h3>
        <p>
          A research prototype that helps you describe symptoms, see possible conditions and book a doctor. It is not a
          medical device, it is not clinically validated, and its answers are not reviewed by a clinician. It never
          gives a diagnosis or a prescription. In an emergency call 112, or 108 for an ambulance.
        </p>
      </section>

      <section>
        <h3 className="font-semibold text-slate-900 mb-1">What we store, and why</h3>
        <ul className="list-disc pl-5 space-y-1">
          <li>Your name, email and role (patient or doctor), to run your account.</li>
          <li>A hashed password — we cannot read it.</li>
          <li>Your phone number, if you give one, encrypted.</li>
          <li>Your appointments (doctor, time, status) and any note you add, the note encrypted.</li>
          <li>When you agreed to this notice and which version you agreed to.</li>
        </ul>
        <p className="mt-2">We do not collect your date of birth, address or any government ID.</p>
      </section>

      <section>
        <h3 className="font-semibold text-slate-900 mb-1">What we do not store</h3>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            Your chat messages are not saved on our server. During a conversation the server remembers only the list
            of recognised symptoms (not your words) for up to 30 minutes, then forgets it.
          </li>
          <li>Your location, if you share it, is used for that one search for nearby doctors and is not saved.</li>
        </ul>
      </section>

      <section>
        <h3 className="font-semibold text-slate-900 mb-1">Who else receives data</h3>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Groq, Inc.</strong> — when the server is configured with <code>LLM_PROVIDER=groq</code>, the text
            you type in the health assistant is sent to Groq&apos;s hosted language model to extract symptom phrases
            and write the explanation. Each answer shows which model wrote it. With the BioMedLM option the text stays
            on the project&apos;s own server.
          </li>
          <li>
            <strong>OpenStreetMap</strong> — the doctor map loads map tiles from OpenStreetMap servers, which see your
            IP address and the map area you view.
          </li>
          <li>Doctors you book with see your name, the appointment time and your note.</li>
        </ul>
        <p className="mt-2">Health information shown in answers is courtesy of MedlinePlus from the National Library of Medicine (MedlinePlus.gov).</p>
      </section>

      <section>
        <h3 className="font-semibold text-slate-900 mb-1">Your rights</h3>
        <p>
          From your{" "}
          <Link href="/account" className="text-green-700 underline">
            account page
          </Link>{" "}
          you can download all data we hold about you, and delete your account. Deleting withdraws your consent: your
          account is removed and your past appointments are anonymised.
        </p>
      </section>
    </div>
  )
}
