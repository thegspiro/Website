# The Logbook website: one image for the API, the worker and migrations.
# The build context is the repository root, because the image also carries
# the customer portal built from frontend/:
#   docker build -f backend/Dockerfile -t logbook-website .

# Build the customer portal (React). Only its static files reach the final
# image; Node and node_modules stay in this stage.
FROM node:22-slim AS portal
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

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
COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/alembic.ini .
COPY backend/alembic alembic
COPY backend/app app
COPY backend/content content
COPY --from=portal /build/dist portal

# A fixed non-root user. /data/help is the volume the worker builds /help into
# and the API serves it from; /data/attachments holds ticket files. Both are
# created here so a new named volume takes this ownership.
RUN groupadd --system --gid 10001 website \
    && useradd --system --uid 10001 --gid website --home-dir /nonexistent --shell /usr/sbin/nologin website \
    && mkdir -p /data/help /data/attachments/.incoming \
    && chown -R website:website /data
USER 10001:10001

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# --proxy-headers is off: the visitor's address comes from CF-Connecting-IP
# (TRUST_CLOUDFLARE_HEADERS), and nothing but the tunnel can reach this port.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-server-header"]
