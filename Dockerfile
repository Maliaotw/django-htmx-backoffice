# 單一映像檔：web、worker、beat 共用。CSS 用 Tailwind standalone CLI 在獨立階段編譯，不需要 Node。

FROM debian:bookworm-slim AS css
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY scripts/build-css.sh scripts/build-css.sh
COPY backoffice backoffice
RUN sh scripts/build-css.sh

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    DJANGO_SETTINGS_MODULE=config.settings.prod
RUN pip install --no-cache-dir "uv>=0.11,<0.12"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
COPY --from=css /app/backoffice/interfaces/web/static/css/app.css backoffice/interfaces/web/static/css/app.css
RUN SECRET_KEY=build-only DATABASE_URL=sqlite:///tmp/build.sqlite3 python manage.py collectstatic --noinput \
    && useradd --create-home --uid 1000 app && mkdir -p /app/media && chown -R app /app/media
USER app
EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["web"]
