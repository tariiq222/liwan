# Stages: `tooling` is the node base with the workspace manifests; `build` (customer) and `vendor-build` (customer plus the
# vendor layer) build .output; `runtime` is the shared run-time prefix; `vendor` and the last stage, `customer`, add the output
# of their build. A build without --target produces `customer`; vendor images are built with --target vendor.
FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS tooling
WORKDIR /repo
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/
COPY packages/contracts/package.json packages/contracts/
COPY packages/commercial-contracts/package.json packages/commercial-contracts/
COPY packages/ui/package.json packages/ui/
COPY apps/control-plane/package.json apps/control-plane/

FROM tooling AS build
RUN npm ci
COPY . .
# The customer build never sees the vendor layer: the build context carries it, so it is removed before anything is built.
RUN rm -rf /repo/vendor
# Nuxt proxy rules are compiled; runtime-only shared mode is insufficient.
ARG LIWAN_TENANCY_MODE=dedicated
ENV LIWAN_TENANCY_MODE=${LIWAN_TENANCY_MODE}
# The Nuxt build outgrows the default V8 heap; the raise is scoped to this step so the runtime image carries none.
RUN NODE_OPTIONS=--max-old-space-size=4096 npm -w apps/web run build

FROM tooling AS vendor-build
COPY vendor/web-layer/package.json vendor/web-layer/
RUN npm ci
COPY . .
# LIWAN_VENDOR_LAYER=1 tells the web build to extend the app with the vendor web layer (the contract with the web build of
# the vendor layer); the customer build above never sets it.
ENV LIWAN_VENDOR_LAYER=1
ARG LIWAN_TENANCY_MODE=dedicated
ENV LIWAN_TENANCY_MODE=${LIWAN_TENANCY_MODE}
RUN NODE_OPTIONS=--max-old-space-size=4096 npm -w apps/web run build

FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS runtime
# Take the Alpine security fixes published since the base image was built. The image bundled npm (with its own
# vulnerable dependencies) is not used at run time, so it goes, with npx and corepack.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOST=0.0.0.0
USER node
EXPOSE 3000
CMD ["node", ".output/server/index.mjs"]

FROM runtime AS vendor
COPY --from=vendor-build /repo/apps/web/.output ./.output

FROM runtime AS customer
COPY --from=build /repo/apps/web/.output ./.output
# The final stage names its user: a customer image never runs as root.
USER node
