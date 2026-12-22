# The ops console: a static single-page app behind nginx, which also proxies /v1 to the API so
# the console and API share one origin (no CORS, and the live stream passes unbuffered).
# Build from frontend/:  docker build -f apps/console/Dockerfile -t support-console .
# Run:                   docker run -p 8080:8080 -e API_UPSTREAM=http://api:8000 support-console

FROM node:22-alpine AS build
WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml tsconfig.base.json ./
COPY packages/brand/package.json packages/brand/
COPY apps/console/package.json apps/console/
RUN pnpm install --frozen-lockfile --filter @support/console...
COPY packages/brand packages/brand
COPY apps/console apps/console
RUN pnpm --filter @support/console build

FROM nginx:1.27-alpine
ENV API_UPSTREAM=http://api:8000
COPY apps/console/nginx.conf.template /etc/nginx/templates/default.conf.template
RUN rm -rf /usr/share/nginx/html/*
COPY --from=build /app/apps/console/dist /usr/share/nginx/html
EXPOSE 8080
