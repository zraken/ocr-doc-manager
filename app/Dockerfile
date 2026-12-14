FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

ARG APP_UID=1000
ARG APP_GID=1000

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates libjpeg62-turbo zlib1g \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

RUN groupadd -g "${APP_GID}" app 2>/dev/null || true \
 && useradd -u "${APP_UID}" -g "${APP_GID}" -m -s /bin/bash app 2>/dev/null || true

WORKDIR /app
COPY ocrbench /app/ocrbench
COPY tests /app/tests

ENV PYTHONPATH=/app

USER ${APP_UID}:${APP_GID}

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD ["python", "-m", "ocrbench.healthcheck"]

CMD ["uvicorn", "ocrbench.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
