FROM node:24-alpine AS base
WORKDIR /app

FROM base AS dependencies
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci

FROM base AS builder
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
COPY apps/web/package.json apps/web/package-lock.json ./
COPY --from=dependencies /app/node_modules ./node_modules
COPY apps/web/ ./
RUN test -n "$NEXT_PUBLIC_API_URL"
RUN mkdir -p public && npm run build

FROM base AS production-dependencies
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --omit=dev

FROM base AS runner
ENV NODE_ENV=production
COPY --from=production-dependencies /app/node_modules ./node_modules
COPY --from=builder /app/package.json ./package.json
COPY --from=builder /app/package-lock.json ./package-lock.json
COPY --from=builder /app/next.config.ts ./next.config.ts
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next ./.next
EXPOSE 3000
CMD ["npm", "run", "start", "--", "--hostname", "0.0.0.0"]
