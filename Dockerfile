# Business Brain in one image: the core, the operator console, the owner's app and the
# WhatsApp webhook. See docs/DEPLOY.md.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# Slow links happen. A download that stalls is retried, not fatal.
ENV PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=6 UV_HTTP_TIMEOUT=180
WORKDIR /app

COPY requirements.txt .
# The image's own pip is too old to resolve some of these wheels. uv is what the project uses anyway.
RUN pip install --upgrade pip uv && uv pip install --system --no-cache -r requirements.txt

COPY mcp_server ./mcp_server
COPY channels ./channels
COPY scripts ./scripts
COPY supabase ./supabase
COPY evals ./evals
COPY run.py README.md ./

# Not root. /app/.local holds the kept secret when SHARE_SECRET is not set.
RUN useradd --create-home --uid 10001 brain && mkdir -p /app/.local && chown -R brain:brain /app
USER brain

EXPOSE 8630 8620 8610 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8630/health', timeout=4).status == 200 else 1)"

# Bring the database up to date, then start everything.
CMD ["sh", "-c", "python scripts/db_migrate.py && exec python run.py"]
