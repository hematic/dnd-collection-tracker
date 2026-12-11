# syntax=docker/dockerfile:1

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN python -m venv --without-pip /opt/venv
COPY requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip --python /opt/venv/bin/python install --require-hashes --only-binary=:all: -r requirements.lock

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DND_TRACKER_DATA=/data \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata

LABEL org.opencontainers.image.title="D&D Collection Tracker" \
      org.opencontainers.image.description="A self-hosted bookshelf for your Dungeons & Dragons collection." \
      org.opencontainers.image.source="https://github.com/hematic/dnd-collection-tracker" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app

# Install OCR runtime library + English traineddata (PyMuPDF loads libtesseract directly,
# so the tesseract CLI and tesseract-ocr-osd are not needed) and remove pip/ensurepip
# (which vendor urllib3 and setuptools that image scanners flag, e.g. CVE-2026-97689,
# CVE-2025-47273). apt-get upgrade pulls in Debian security fixes published since the base
# image was rebuilt. Kept before COPY steps so Python dependency or app edits reuse this OS layer.
# That reuse also means a cached copy of this layer can predate a security fix: bump the date
# to rebuild it when the image scan reports a package that Debian has already fixed.
ARG OS_UPDATES_AS_OF=2026-12-11
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    : "OS packages as of ${OS_UPDATES_AS_OF}" \
    && rm -f /etc/apt/apt.conf.d/docker-clean \
    && echo 'Binary::apt::APT::Keep-Downloaded-Packages "true";' > /etc/apt/apt.conf.d/keep-cache \
    && apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libtesseract5 tesseract-ocr-eng \
    && rm -rf "$(python -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).parent / "_bundled")')" \
    && python -m pip uninstall -y pip \
    && ! python -m pip --version 2>/dev/null \
    && groupadd -g 1000 tracker \
    && useradd -u 1000 -g 1000 -M -s /usr/sbin/nologin tracker \
    && mkdir -p /data /pdfs \
    && chown tracker:tracker /data

COPY --from=builder /opt/venv /opt/venv
COPY data/catalog.json ./data/catalog.json
COPY static ./static
COPY app ./app
COPY VERSION CHANGELOG.md ./
RUN python -m compileall -q /app/app \
    && python -m app.version --check

# Run as an unprivileged user. docker-compose.yml overrides it with PUID:PGID to match the
# owner of the data folder on the host.
USER tracker

VOLUME ["/data"]
EXPOSE 8000
# One check for both services: the web app must answer /healthz, and the OCR worker must
# keep renewing its queue lease. app/healthcheck.py tells them apart by the container's command.
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --start-interval=5s --retries=3 \
  CMD ["python", "-m", "app.healthcheck"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
