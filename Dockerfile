# syntax=docker/dockerfile:1
#
# MedLink web image (P8.2): Next.js `output: "standalone"`, node:22-alpine, non-root.
#
# Build from the repo root:   docker build -t medlink/web:local .
#
# BACKEND_URL is a build arg AND a runtime env var: Next.js evaluates `rewrites()` in
# next.config.mjs during `next build` and stores the result in the routes manifest, so the
# `/api/v1/*` -> backend rewrite target must be known at build time. The default
# (http://api:8000) is the API's service name in both docker-compose and the Kubernetes manifests.
# Nothing NEXT_PUBLIC_* is set here: no secret may reach the browser bundle.

ARG NODE_IMAGE=node:22-alpine

# ---------------------------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

# ---------------------------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS builder
WORKDIR /app
ARG BACKEND_URL=http://api:8000
ENV BACKEND_URL=${BACKEND_URL} \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build
RUN test -f .next/standalone/server.js \
 || { echo 'next.config.mjs must set output: "standalone"' >&2; exit 1; }

# ---------------------------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS runner
WORKDIR /app
ARG BACKEND_URL=http://api:8000
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0 \
    BACKEND_URL=${BACKEND_URL}

RUN addgroup -S -g 1001 nodejs && adduser -S -u 1001 -G nodejs nextjs

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000

# busybox wget ships with alpine; no extra packages needed.
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1

CMD ["node", "server.js"]
