# deploy/ai-egress/Dockerfile — build context: deploy/ai-egress
# The one outbound path of the `ai` container: Squid from the distribution package, configured at every start by
# render.sh from AI_EGRESS_HOSTS and the tenant host files, which watch-tenant-hosts.sh applies while squid runs. The
# base is the repository's pinned Debian bookworm image (the same digest the Odoo image builds on), so no floating tag
# enters the build. Debian's `proxy` user (uid/gid 13) owns the tmpfs
# runtime directories, so the container runs without root and without a single capability.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
# Take the Debian security fixes published since the base image was built.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends squid \
    && rm -rf /var/lib/apt/lists/* \
    # The compose file grants these tmpfs directories to 13:13; fail the build, not the start, if that changes.
    && test "$(id -u proxy)" = 13 && test "$(id -g proxy)" = 13 \
    && mkdir -p /run/squid /var/spool/squid /var/log/squid \
    && chown -R proxy:proxy /run/squid /var/spool/squid /var/log/squid \
    && chmod 0750 /run/squid /var/spool/squid /var/log/squid
COPY --chown=proxy:proxy render.sh watch-tenant-hosts.sh entrypoint.sh /usr/local/lib/ai-egress/
# /egress is where the compose file mounts the tenant host volume (read-only here, written by the `ai` container, uid
# 10001). A new named volume takes this directory's owner, so it is the ai user's whichever container starts first.
RUN chmod 0755 /usr/local/lib/ai-egress/*.sh \
    && mkdir /egress && chown 10001:10001 /egress && chmod 0755 /egress
USER proxy
EXPOSE 3128
# entrypoint.sh renders the configuration (render.sh validates the whole allowlist first), has squid check it, starts the
# tenant host watcher in the background, then squid replaces the shell in the foreground: it is the container's main
# process and receives the stop signal directly.
ENTRYPOINT ["/bin/sh", "/usr/local/lib/ai-egress/entrypoint.sh"]
