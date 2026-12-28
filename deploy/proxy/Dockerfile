# deploy/proxy/Dockerfile — build context: repository root
# Official Caddy does not ship rate_limit. This image overlays one xcaddy
# build, with github.com/mholt/caddy-ratelimit, onto the official runtime.
ARG CADDY_VERSION=2.11.7
ARG XCADDY_VERSION=0.4.7
# An untagged commit of master (5625512f24f6f59d6f64fb3aafe5eecff0b286db, 2026-06-12): upstream has no tag after v0.1.0, and v0.1.0 has no
# `ipv6_prefix` and silently ignores every zone option it does not know. This commit groups IPv6 clients and refuses an unknown option.
ARG RATELIMIT_MODULE=github.com/mholt/caddy-ratelimit@v0.1.1-0.20260612195517-5625512f24f6
# Caddy 2.11.7 builds against go-jose v4.1.5, x/net v0.59.0 and klauspost/compress v1.20.1, which carry fixed vulnerabilities: build with the fixed releases.
ARG GO_JOSE_MODULE=github.com/go-jose/go-jose/v4@v4.1.6
ARG X_NET_MODULE=golang.org/x/net@v0.64.0
ARG COMPRESS_MODULE=github.com/klauspost/compress@v1.20.2
# The builder image ships Go 1.27.3 (stdlib HIGH CVEs fixed in 1.27.5): compile with the fixed toolchain, checksum-verified by the Go sum database.
ARG GO_TOOLCHAIN=go1.27.5

FROM caddy:${CADDY_VERSION}-builder@sha256:c4cd20eaa0b69112fd5d4f721ffc9671687e1d5d0b155c8620cf7546dbef94c0 AS build
ARG XCADDY_VERSION
ARG RATELIMIT_MODULE
ARG GO_JOSE_MODULE
ARG X_NET_MODULE
ARG COMPRESS_MODULE
ARG GO_TOOLCHAIN
ENV GOTOOLCHAIN=${GO_TOOLCHAIN}
RUN go install github.com/caddyserver/xcaddy/cmd/xcaddy@v${XCADDY_VERSION} \
    && xcaddy build \
      --with "${RATELIMIT_MODULE}" \
      --replace "github.com/go-jose/go-jose/v4=${GO_JOSE_MODULE}" \
      --replace "golang.org/x/net=${X_NET_MODULE}" \
      --replace "github.com/klauspost/compress=${COMPRESS_MODULE}"

FROM caddy:${CADDY_VERSION}@sha256:36c24ad91a7ff7bc4c87fe22bfa8df3c4b18da0773d73fc12ee2c52b98c0bb7e
# The Alpine base of the official image lags security releases: take every fix published since it was built.
RUN apk upgrade --no-cache
COPY --from=build /usr/bin/caddy /usr/bin/caddy
# Caddy runs as a non-root user that may bind ports 80/443 only through the NET_BIND_SERVICE file capability
# (the copied binary lost the official image's capability, so it is set again). /data and /config are the
# only writable paths; compose mounts a volume on /data and a tmpfs on /config.
RUN addgroup -S -g 10002 caddy \
    && adduser -S -u 10002 -G caddy -h /data -s /sbin/nologin caddy \
    && mkdir -p /data /config \
    && chown caddy:caddy /data /config \
    && setcap cap_net_bind_service=+ep /usr/bin/caddy \
    && caddy list-modules | grep -q 'http.handlers.rate_limit'
USER caddy
