# syntax=docker/dockerfile:1.7
# Web image: Next.js standalone server, built on Node 24 Alpine and run on distroless Node 24 (uid 65532).

FROM node:24-alpine AS base
ENV NEXT_TELEMETRY_DISABLED=1
RUN corepack enable
WORKDIR /app

FROM base AS deps
COPY package.json pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm,target=/root/.local/share/pnpm/store pnpm install --frozen-lockfile

FROM base AS build
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# Inlined into the client bundle at build time: the browser calls the API at this URL.
ARG NEXT_PUBLIC_API_URL=http://localhost:8104
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN pnpm build

# Distroless runtime: Node and the app only. No shell, package manager or busybox to patch or exploit.
FROM gcr.io/distroless/nodejs24-debian13:nonroot AS run
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build --chown=65532:65532 /app/.next/standalone ./
COPY --from=build --chown=65532:65532 /app/.next/static ./.next/static
USER 65532:65532
EXPOSE 3000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["/nodejs/bin/node", "-e", "fetch('http://127.0.0.1:3000/').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
# The image's entrypoint is node, so the command is the script.
CMD ["server.js"]
