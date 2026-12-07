# Local development image. Production runs on the golden AMI, not Docker.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv

WORKDIR /srv/app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

RUN useradd --system --no-create-home bix
USER bix

EXPOSE 8080
CMD ["/srv/app/.venv/bin/uvicorn", "bix_app.main:app", "--host", "0.0.0.0", "--port", "8080"]
