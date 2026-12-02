# syntax=docker/dockerfile:1

# ---- build stage -------------------------------------------------------------
# Dependencies are installed into a virtualenv so the runtime stage can copy a
# self-contained tree without a compiler or the build toolchain.
FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# lxml is trafilatura's HTML backend; it needs the C toolchain at build time.
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        build-essential \
        libxml2-dev \
        libxslt1-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# The package is installed from pyproject.toml, so the image and a local
# `pip install -e .` resolve the same dependency set. LICENSE is copied
# because pyproject.toml declares it as a license file.
COPY pyproject.toml README.md LICENSE /tmp/
COPY src/ /tmp/src/
RUN pip install --no-cache-dir /tmp

# ---- runtime stage -----------------------------------------------------------
FROM python:3.12-slim AS runtime

# Runtime shared libraries only: no compiler, no headers.
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        libxml2 \
        libxslt1.1 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# The service runs as an unprivileged user. It owns only the state directory,
# which is the single path the container writes to.
RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --home-dir /home/app --create-home app

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# The state directory is the only path the service persists to. Declaring it as a
# volume gives `docker run` an anonymous volume by default and gives an
# orchestrator a named volume to mount, so the store survives container
# replacement either way.
RUN mkdir -p /var/lib/agentmemory-web-ingest \
    && chown -R app:app /var/lib/agentmemory-web-ingest

ENV WEB_INGEST_STATE_DIR=/var/lib/agentmemory-web-ingest \
    WEB_INGEST_WEB_HOST=0.0.0.0 \
    WEB_INGEST_WEB_PORT=8787

USER app
VOLUME ["/var/lib/agentmemory-web-ingest"]
EXPOSE 8787

# The container's health is the service's ability to reach agentmemory — the
# one dependency it cannot work without. The check runs the agentmemory
# authentication handshake rather than probing the web page, so it is meaningful
# in `run` mode, where no web server is listening.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["agentmemory-web-ingest", "healthcheck"]

ENTRYPOINT ["agentmemory-web-ingest"]
CMD ["run"]
