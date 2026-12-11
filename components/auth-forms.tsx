"use client";

import type React from "react";
import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { homeForRole, safeNext, useAuth } from "@/lib/auth-context";
import { ApiError } from "@/lib/api";
import { PrivacyNoticeShort } from "@/components/privacy/PrivacyNotice";

const inputCls =
  "w-full px-4 py-2 border border-input rounded-lg focus:outline-none focus:ring-2 focus:ring-primary";

function errorText(err: unknown, fallback: string) {
  if (err instanceof ApiError) {
    if (err.status === 401) return "Wrong email or password.";
    return err.message;
  }
  return fallback;
}

// ---------------------------
// LOGIN FORM
// ---------------------------
export function LoginForm() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  const { login } = useAuth();
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setIsLoading(true);
    try {
      const me = await login(email, password);
      router.push(next ?? homeForRole(me.role));
    } catch (err) {
      setError(errorText(err, "Failed to log in. Please try again."));
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Card className="p-6 w-full max-w-md">
      <h2 className="text-2xl font-bold mb-6">Login</h2>
      {next && <p className="text-sm text-slate-500 mb-4">Please log in to continue.</p>}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="login-email" className="block text-sm font-medium mb-2">Email</label>
          <input id="login-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required className={inputCls} placeholder="you@example.com" />
        </div>

        <div>
          <label htmlFor="login-password" className="block text-sm font-medium mb-2">Password</label>
          <input id="login-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required className={inputCls} placeholder="••••••••" />
        </div>

        {error && <div className="text-sm text-red-500" role="alert">{error}</div>}

        <Button type="submit" className="w-full" disabled={isLoading}>
          {isLoading ? "Logging in..." : "Login"}
        </Button>
      </form>
    </Card>
  );
}

// ---------------------------
// SIGNUP FORM
// ---------------------------
export function SignupForm() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<"patient" | "doctor">("patient");
  // P7.9: consent is opt-in — unticked by default and required to submit.
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  const { signup } = useAuth();
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (!consent) {
      setError("Please read the privacy notice and tick the consent box to create an account.");
      return;
    }
    setIsLoading(true);
    try {
      const me = await signup({ email, password, name, role, consent });
      router.push(next ?? homeForRole(me.role));
    } catch (err) {
      setError(errorText(err, "Failed to create account. Please try again."));
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Card className="p-6 w-full max-w-md">
      <h2 className="text-2xl font-bold mb-6">Create Account</h2>

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="signup-name" className="block text-sm font-medium mb-2">Full Name</label>
          <input id="signup-name" type="text" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} className={inputCls} placeholder="Your name" />
        </div>

        <div>
          <label htmlFor="signup-email" className="block text-sm font-medium mb-2">Email</label>
          <input id="signup-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required className={inputCls} placeholder="you@example.com" />
        </div>

        <div>
          <label htmlFor="signup-password" className="block text-sm font-medium mb-2">Password</label>
          <input id="signup-password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} className={inputCls} placeholder="At least 8 characters" />
        </div>

        <div>
          <label htmlFor="signup-role" className="block text-sm font-medium mb-2">I am a</label>
          <select id="signup-role" value={role} onChange={(e) => setRole(e.target.value as "patient" | "doctor")} className={inputCls}>
            <option value="patient">Patient</option>
            <option value="doctor">Doctor</option>
          </select>
          {role === "doctor" && (
            <p className="text-xs text-slate-500 mt-1">
              New doctor accounts stay hidden from search until an administrator verifies them.
            </p>
          )}
        </div>

        <PrivacyNoticeShort />

        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            className="mt-1"
            data-testid="consent"
            aria-describedby="consent-text"
          />
          <span id="consent-text">
            I have read the{" "}
            <Link href="/privacy" target="_blank" className="text-green-700 underline">privacy notice</Link>{" "}
            and agree that MedLink stores and processes my data as described there.
          </span>
        </label>

        {error && <div className="text-sm text-red-500" role="alert">{error}</div>}

        <Button type="submit" className="w-full" disabled={isLoading || !consent}>
          {isLoading ? "Creating account..." : "Sign Up"}
        </Button>
      </form>
    </Card>
  );
}
