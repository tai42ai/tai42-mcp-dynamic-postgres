FROM ghcr.io/astral-sh/uv:0.11.26 AS uv

FROM python:3.13-slim AS build

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

# Copy only what is needed to build and install the package.
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY src ./src

# Install the versions of uv.lock without the tools of development, with the interpreter of the image.
RUN uv sync --locked --no-dev --no-editable --compile-bytecode --no-python-downloads

FROM python:3.13-slim

WORKDIR /app

COPY --from=build /app/.venv ./.venv

# Set environment variables (override via command line or docker-compose)
ENV PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

# Run as an unprivileged user rather than root. Its home holds the generated tool files.
RUN useradd --system --create-home app
USER app

# Default command (can be overridden)
CMD ["tai42-mcp-dynamic-postgres"]
