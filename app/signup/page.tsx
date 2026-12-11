import { Suspense } from "react"
import Link from "next/link"
import { SignupForm } from "@/components/auth-forms"

export default function Page() {
  return (
    <main className="min-h-screen flex items-center justify-center pt-28 pb-12 px-4">
      <div className="w-full max-w-md">
        <Suspense fallback={null}>
          <SignupForm />
        </Suspense>
        <p className="text-center mt-6 text-muted-foreground">
          Already have an account?{" "}
          <Link href="/login" className="text-primary hover:underline font-semibold">
            Login
          </Link>
        </p>
      </div>
    </main>
  )
}
