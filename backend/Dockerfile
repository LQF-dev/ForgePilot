FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*
WORKDIR /service
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
ENV PATH="/service/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY . .
USER 10001
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
