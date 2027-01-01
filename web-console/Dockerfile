FROM node:22-alpine AS base

FROM base AS deps
ARG NPM_REGISTRY=https://registry.npmmirror.com
WORKDIR /workspace/web-console
COPY web-console/package.json web-console/package-lock.json ./
RUN npm config set registry $NPM_REGISTRY && npm ci

FROM base AS builder
WORKDIR /workspace/web-console
COPY --from=deps /workspace/web-console/node_modules ./node_modules
COPY web-console/ ./
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8100
ARG NEXT_PUBLIC_HARNESS_BASE_URL=http://localhost:8200
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
ENV NEXT_PUBLIC_HARNESS_BASE_URL=$NEXT_PUBLIC_HARNESS_BASE_URL
RUN npm run build

FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
ENV PORT=3000
COPY --from=builder /workspace/web-console/.next/standalone ./
COPY --from=builder /workspace/web-console/.next/static ./.next/static
COPY --from=builder /workspace/web-console/public ./public
EXPOSE 3000
CMD ["node", "server.js"]
