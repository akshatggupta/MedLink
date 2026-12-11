// No secret may ever appear in this file or in a NEXT_PUBLIC_* variable (plan README rule 4).
// BACKEND_URL is read on the server only: by the rewrite below and by server components.
const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:8000"
const isDev = process.env.NODE_ENV !== "production"

// Content-Security-Policy. Next.js injects inline bootstrap scripts, so 'unsafe-inline' is
// needed for scripts without a nonce setup; dev mode additionally needs 'unsafe-eval'.
// Map tiles come from OpenStreetMap; everything else is same-origin (the API goes through
// the /api/v1 rewrite, so connect-src stays 'self').
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org",
  "font-src 'self' data:",
  `connect-src 'self'${isDev ? " ws: wss:" : ""}`,
  "worker-src 'self' blob:",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ")

const securityHeaders = [
  { key: "Content-Security-Policy", value: csp },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  // Geolocation is used (with permission) for "doctors near me"; nothing else.
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(self), payment=()" },
]

/** @type {import('next').NextConfig} */
const nextConfig = {
  // The web Docker image (P8) copies .next/standalone.
  output: "standalone",
  typescript: {
    ignoreBuildErrors: false,
  },
  images: {
    unoptimized: true,
  },
  poweredByHeader: false,
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${BACKEND_URL}/api/v1/:path*`,
      },
    ]
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }]
  },
}

export default nextConfig
