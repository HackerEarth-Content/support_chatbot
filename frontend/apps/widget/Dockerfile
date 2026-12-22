# The chat widget: widget.html (loaded in an iframe), embed.js (the loader host pages include)
# and their assets, behind nginx, which also proxies /v1 to the API.
# Build from frontend/:  docker build -f apps/widget/Dockerfile -t support-widget .
# Run:                   docker run -p 8081:8080 -e API_UPSTREAM=http://api:8000 support-widget
# WITH_DEMO=true also serves / as a stand-in host page with the widget, for local testing only.

FROM node:22-alpine AS build
WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml tsconfig.base.json ./
COPY packages/brand/package.json packages/brand/
COPY apps/widget/package.json apps/widget/
RUN pnpm install --frozen-lockfile --filter @support/widget...
COPY packages/brand packages/brand
COPY apps/widget apps/widget
RUN pnpm --filter @support/widget build
ARG WITH_DEMO=false
RUN if [ "$WITH_DEMO" = "true" ]; then \
      sed 's#import "/src/embed.ts";#import "/embed.js";#' apps/widget/demo.html > apps/widget/dist/index.html; \
    fi

FROM nginx:1.27-alpine
ENV API_UPSTREAM=http://api:8000
# Pages allowed to frame the widget (the platform and community origins in production).
ENV FRAME_ANCESTORS="'self'"
COPY apps/widget/nginx.conf.template /etc/nginx/templates/default.conf.template
# Drop nginx's own welcome page: without the demo, / is a 404.
RUN rm -rf /usr/share/nginx/html/*
COPY --from=build /app/apps/widget/dist /usr/share/nginx/html
EXPOSE 8080
