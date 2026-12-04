FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DND_TRACKER_DATA=/data

WORKDIR /app
COPY requirements.txt .
# pip is only needed at build time. It vendors its own urllib3 and setuptools, which image
# scanners flag (e.g. CVE-2026-97689, CVE-2025-47273), so remove it and ensurepip's bundled
# copy once the requirements are installed. apt-get upgrade pulls in Debian security fixes
# published since the base image was last rebuilt.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && rm -rf "$(python -c 'import ensurepip, pathlib; print(pathlib.Path(ensurepip.__file__).parent / "_bundled")')" \
    && python -m pip uninstall -y pip \
    && ! python -m pip --version 2>/dev/null

COPY app ./app
COPY static ./static
COPY data/catalog.json ./data/catalog.json
COPY VERSION CHANGELOG.md ./
RUN python -m app.version --check

# Run as an unprivileged user. docker-compose.yml overrides it with PUID:PGID to match the
# owner of the data folder on the host.
RUN groupadd -g 1000 tracker && useradd -u 1000 -g 1000 -M -s /usr/sbin/nologin tracker \
    && mkdir -p /data /pdfs && chown tracker:tracker /data
USER tracker

VOLUME ["/data"]
EXPOSE 8000
# One check for both services: the web app must answer /healthz, and the OCR worker must
# keep renewing its queue lease. app/healthcheck.py tells them apart by the container's command.
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --start-interval=5s --retries=3 \
  CMD ["python", "-m", "app.healthcheck"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
