FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements-docker.txt ./requirements-docker.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --require-hashes --only-binary=:all: \
        -r requirements-docker.txt \
    && addgroup --system app \
    && adduser --system --ingroup app app

EXPOSE 8000

CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]

FROM base AS local-ai
COPY requirements-classifier.txt requirements-lora-inference.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --index-url https://download.pytorch.org/whl/cpu \
        --only-binary=:all: "torch==2.14.1+cpu" \
    && python -m pip install -r requirements-lora-inference.txt \
    && python -m pip check
COPY app ./app
USER app

# Keep the default build free of optional ML dependencies.
FROM base AS api
COPY app ./app
USER app
