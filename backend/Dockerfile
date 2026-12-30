FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*
WORKDIR /service
COPY --chmod=0644 pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
ENV PATH="/service/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --chmod=0644 alembic.ini ./
COPY app/ ./app/
COPY migrations/ ./migrations/
COPY tests/ ./tests/
# Keep the code root-owned and traversable without changing virtualenv permissions.
RUN chmod -R u=rwX,go=rX app migrations tests
USER 10001
RUN test -r pyproject.toml && test -r alembic.ini && test -r app/main.py && python -m alembic heads
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
