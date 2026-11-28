# Pajoru web image (Next.js standalone output)
FROM node:22-alpine AS deps
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
# Next.js resolves rewrites at build time: the API origin is baked into the routes manifest.
ARG NEXUS_API_URL=http://api:8000
ENV NEXT_TELEMETRY_DISABLED=1 NEXUS_API_URL=${NEXUS_API_URL}
COPY --from=deps /app/node_modules ./node_modules
COPY frontend/ ./
RUN npm run build

FROM node:22-alpine AS run
WORKDIR /app
# Server components (published Trader Cards and their preview images) read the API at run time.
ARG NEXUS_API_URL=http://api:8000
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0 NEXUS_API_URL=${NEXUS_API_URL}
RUN addgroup -S nexus && adduser -S nexus -G nexus
COPY --from=build --chown=nexus:nexus /app/.next/standalone ./
COPY --from=build --chown=nexus:nexus /app/.next/static ./.next/static
COPY --from=build --chown=nexus:nexus /app/public ./public
USER nexus
EXPOSE 3000
CMD ["node", "server.js"]
