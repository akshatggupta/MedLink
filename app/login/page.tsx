import { Suspense } from "react"
import Link from "next/link"
import { LoginForm } from "@/components/auth-forms"

export default function Page() {
  return (
    <main className="min-h-screen flex items-center justify-center pt-28 pb-12 px-4">
      <div className="w-full max-w-md">
        <Suspense fallback={null}>
          <LoginForm />
        </Suspense>
        <p className="text-center mt-6 text-muted-foreground">
          Don&apos;t have an account?{" "}
          <Link href="/signup" className="text-primary hover:underline font-semibold">
            Sign up
          </Link>
        </p>
      </div>
    </main>
  )
}
