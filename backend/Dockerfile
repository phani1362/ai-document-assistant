FROM python:3.15-slim

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"

# Run as an unprivileged user.
RUN useradd --create-home --uid 1000 user
WORKDIR /app
RUN chown user:user /app
USER user

COPY --chown=user:user pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY --chown=user:user . .

EXPOSE 8000
# Apply pending migrations, then serve. `exec` makes uvicorn PID 1 so it
# receives SIGTERM and shuts down cleanly. Render sets $PORT.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
