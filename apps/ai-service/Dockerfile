FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
WORKDIR /app
# Every package comes from the hashed lock (requirements.txt, regenerated as README.md describes). The runtime set goes to
# its own prefix, so the build backend (requirements-build.txt) never reaches the final image.
COPY requirements.txt requirements-build.txt ./
RUN pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.txt \
    && pip install --no-cache-dir --require-hashes -r requirements-build.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps --no-build-isolation --prefix=/install .

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# Take the Debian security fixes published since the base image was built.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 ai \
    # The compose file mounts the tenant host volume here (read-only in ai-egress, which creates it with the same owner).
    && mkdir /egress && chown ai:ai /egress
COPY --from=build /install/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=build /install/bin/uvicorn /usr/local/bin/uvicorn
USER ai
EXPOSE 8600
HEALTHCHECK --interval=10s --timeout=3s --retries=6 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8600/healthz', timeout=2)"
CMD ["uvicorn", "liwan_ai_service.service:app", "--host", "0.0.0.0", "--port", "8600"]
