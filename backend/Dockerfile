# The Logbook website: one image for the API, the worker and migrations.
#   docker build -t logbook-website backend/
FROM python:3.13-slim

# git: the worker clones The Logbook's repository to build /help.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY alembic alembic
COPY app app
COPY content content

# A fixed non-root user. /data/help is the volume the worker builds /help into
# and the API serves it from; it is created here so a new named volume takes
# this ownership.
RUN groupadd --system --gid 10001 website \
    && useradd --system --uid 10001 --gid website --home-dir /nonexistent --shell /usr/sbin/nologin website \
    && mkdir -p /data/help \
    && chown -R website:website /data
USER 10001:10001

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# --proxy-headers is off: the visitor's address comes from CF-Connecting-IP
# (TRUST_CLOUDFLARE_HEADERS), and nothing but the tunnel can reach this port.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-server-header"]
