# deploy/odoo-mail/Dockerfile — build context: deploy/odoo-mail
# The send-only SMTP relay of the shared overlay (relay.py: standard library only, no package is installed). The base is
# the repository's pinned Debian bookworm Python image (the same digest the Odoo and ai-egress images build on), so no
# floating tag enters the build. Nothing needs root: it listens on an unprivileged port, keeps no queue and writes no file.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
# Take the Debian security fixes published since the base image was built.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY relay.py /usr/local/lib/odoo-mail/relay.py
RUN chmod 0644 /usr/local/lib/odoo-mail/relay.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# The compose file runs it as the same numeric user with every capability dropped and a read-only root.
USER 10002:10002
EXPOSE 2525
ENTRYPOINT ["python3", "-I", "/usr/local/lib/odoo-mail/relay.py"]
