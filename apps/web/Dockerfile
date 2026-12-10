FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS build
WORKDIR /repo
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/
COPY packages/contracts/package.json packages/contracts/
COPY packages/commercial-contracts/package.json packages/commercial-contracts/
COPY packages/ui/package.json packages/ui/
COPY apps/control-plane/package.json apps/control-plane/
RUN npm ci
COPY . .
# Nuxt proxy rules are compiled; runtime-only shared mode is insufficient.
ARG LIWAN_TENANCY_MODE=dedicated
ENV LIWAN_TENANCY_MODE=${LIWAN_TENANCY_MODE}
# The Nuxt build outgrows the default V8 heap; the raise is scoped to this step so the runtime image carries none.
RUN NODE_OPTIONS=--max-old-space-size=4096 npm -w apps/web run build

FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53
# Take the Alpine security fixes published since the base image was built. The image bundled npm (with its own
# vulnerable dependencies) is not used at run time, so it goes, with npx and corepack.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOST=0.0.0.0
COPY --from=build /repo/apps/web/.output ./.output
USER node
EXPOSE 3000
CMD ["node", ".output/server/index.mjs"]
