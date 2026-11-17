# Katsu AI — sandbox runner image
#
# A deliberately boring image: python + node + ffmpeg + git + zip. It runs an
# HTTP runner that executes commands inside /workspace/<job_id> and can return
# the workspace as a ZIP. It never mounts the host, the Docker socket or the
# application data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    NODE_OPTIONS=--max-old-space-size=1024 \
    SANDBOX_WORKSPACE=/workspace

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates git zip unzip jq \
        ffmpeg fonts-dejavu-core \
        nodejs npm \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY runner.py ./

# Non-root runtime user; the workspace is the only writable place.
RUN useradd --create-home --uid 10002 --shell /usr/sbin/nologin sandbox \
    && mkdir -p /workspace \
    && chown -R sandbox:sandbox /workspace
USER sandbox

EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://localhost:8100/health || exit 1

CMD ["uvicorn", "runner:app", "--host", "0.0.0.0", "--port", "8100", "--workers", "1"]
