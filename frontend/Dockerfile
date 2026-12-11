# Builds the SPA, then serves it with Caddy (automatic HTTPS) which also reverse-proxies /api.
FROM node:22-alpine AS build
WORKDIR /ui
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2.8-alpine
COPY --from=build /ui/dist /srv
