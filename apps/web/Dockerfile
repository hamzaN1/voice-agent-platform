# Next.js standalone build. /api and /voice rewrites are resolved at build
# time: pass API_ORIGIN / VOICE_ORIGIN as build args if they aren't on localhost.
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
ARG API_ORIGIN=http://127.0.0.1:8700
ARG VOICE_ORIGIN=http://127.0.0.1:8701
ENV API_ORIGIN=$API_ORIGIN VOICE_ORIGIN=$VOICE_ORIGIN NEXT_TELEMETRY_DISABLED=1 NEXT_STANDALONE=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3070
RUN addgroup -S app && adduser -S app -G app
COPY --from=build --chown=app:app /app/.next/standalone ./
COPY --from=build --chown=app:app /app/.next/static ./.next/static
COPY --from=build --chown=app:app /app/public ./public
USER app
CMD ["node", "server.js"]
