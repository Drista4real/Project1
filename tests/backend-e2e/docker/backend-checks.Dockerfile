FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace/backend
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY tests/backend-e2e/docker/requirements.lock ./requirements.lock
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.lock \
    && groupadd --system checks \
    && useradd --system --gid checks --create-home checks \
    && mkdir -p /reports \
    && chown checks:checks /workspace/backend /reports
COPY backend/pyproject.toml ./pyproject.toml
COPY backend/.env.example ./.env.example
COPY backend/app ./app
COPY backend/scripts ./scripts
COPY backend/tests ./tests
COPY data/taxonomy /workspace/data/taxonomy
COPY tests/backend-e2e/docker/check_branch_coverage.py /workspace/check_branch_coverage.py
USER checks
# Reports are written even when a test fails; the gate then needs branch
# coverage strictly above 90%, so exactly 90% still fails.
CMD ["sh", "-c", "ruff check app tests || exit 1; coverage run --branch --source=app -m pytest -o 'required_plugins=pytest-asyncio>=1.4' --strict-markers --junitxml=/reports/backend.xml; status=$?; coverage json -q -o /reports/coverage.json; coverage html -q -d /reports/coverage-html; [ \"$status\" -eq 0 ] || exit \"$status\"; python /workspace/check_branch_coverage.py /reports/coverage.json"]
