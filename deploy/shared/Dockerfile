# Build context MUST be the repository root. Select dedicated startup with a Compose command override.
FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53
# Take the Alpine security fixes published since the base image was built. The image bundled npm (with its own
# vulnerable dependencies) is not used at run time, so it goes, with npx and corepack.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack
ENV NODE_ENV=production
WORKDIR /app
COPY --chown=node:node deploy/shared/guard.mjs deploy/shared/securityHeaders.mjs deploy/shared/start.mjs deploy/shared/healthcheck.mjs deploy/shared/tiktok-relay.mjs ./deploy/shared/
COPY --chown=node:node deploy/shared/dedicated_guard.mjs deploy/shared/start_dedicated.mjs ./deploy/shared/
COPY --chown=node:node apps/web/server/utils/tenantRegistry.ts apps/web/server/utils/tenantHostResolver.ts apps/web/server/utils/releaseRouting.ts apps/web/server/utils/releaseAssets.ts apps/web/server/utils/bufferAdmission.mjs apps/web/server/utils/serviceAuthorization.ts ./apps/web/server/utils/
# Native type stripping follows exactly these relative imports; no node_modules required.
RUN node --input-type=module -e "const m = await import('./deploy/shared/guard.mjs'); const d = await import('./deploy/shared/dedicated_guard.mjs'); const r = await import('./deploy/shared/tiktok-relay.mjs'); if (typeof m.createGuard !== 'function' || typeof d.createDedicatedGuard !== 'function' || typeof r.createTiktokRelay !== 'function') process.exit(1)"
# The relay's bindings volume inherits this path's ownership, so the unprivileged user can write it.
RUN mkdir -p /var/lib/liwan && chown node:node /var/lib/liwan
USER node
EXPOSE 8080 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["node", "deploy/shared/healthcheck.mjs"]
CMD ["node", "deploy/shared/start.mjs"]
