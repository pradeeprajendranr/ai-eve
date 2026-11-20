# AI-EVE image. One image runs both the API and the dashboard (the command differs per service).
# No secrets are baked in: configuration comes from environment variables at run time.
#
# Layers are ordered so that the slow, network-heavy steps (installing packages) are cached and
# only re-run when the requirements files change, not when ordinary source files change.

FROM python:3.15-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=60 \
    PIP_RETRIES=10

# Build switches (off by default): docker compose build --build-arg INSTALL_OCR=1
ARG INSTALL_OCR=0
ARG INSTALL_POSTGRES=0

# Non-root user. The database lives in /data (a volume).
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin aieve \
    && mkdir -p /data && chown aieve:aieve /data

WORKDIR /app

# 1. The main dependencies. Only requirements.txt is copied here, so editing any other file
#    (including the optional extras) does not trigger a new download.
COPY requirements.txt ./
RUN pip install --upgrade pip \
    && pip install -r requirements.txt

# 2. Optional extras, installed only when switched on.
COPY requirements-postgres.txt requirements-ocr.txt ./
RUN if [ "$INSTALL_POSTGRES" = "1" ]; then pip install -r requirements-postgres.txt; fi \
    && if [ "$INSTALL_OCR" = "1" ]; then \
         apt-get update \
         && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
         && rm -rf /var/lib/apt/lists/* \
         && pip install -r requirements-ocr.txt; \
       fi


# Test image: docker build --target test -t ai-eve:test .   then   docker run --rm ai-eve:test
FROM base AS test
USER root
COPY requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
# .dockerignore keeps .env, databases, virtual environments and study data out of the image.
COPY --chown=aieve:aieve . .
ENV DATABASE_URL=sqlite:////data/ai_eve.db
USER aieve
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]


# The default target (what "docker build ." and docker compose use). It must stay the LAST stage.
FROM base AS runtime
# .dockerignore keeps .env, databases, virtual environments and study data out of the image.
COPY --chown=aieve:aieve . .

# Windows checkouts can leave CRLF line endings, which break shell scripts inside Linux.
RUN sed -i 's/\r$//' docker/entrypoint.sh && chmod 0755 docker/entrypoint.sh

ENV DATABASE_URL=sqlite:////data/ai_eve.db

USER aieve
EXPOSE 8000 8501

# Used by "docker run" and by CI. docker-compose.yml sets a healthcheck per service.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
