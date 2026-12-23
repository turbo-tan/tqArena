FROM ghcr.io/astral-sh/uv:0.11.6 AS uv
FROM python:3.12-slim-bookworm
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy TQ_ARENA_DATA_DIR=/data PYTHONUNBUFFERED=1 PYTHONPATH=/app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY tq_arena ./tq_arena
COPY static ./static
COPY plugins ./plugins
RUN uv sync --locked --no-dev && groupadd --gid 10001 arena && useradd --uid 10001 --gid arena --no-create-home arena && mkdir /data && chown arena:arena /data
ENV PATH="/app/.venv/bin:$PATH"
ENV TQ_ARENA_REQUIRE_AUTH=1
# the account has no home directory: notebook kernels keep their caches here
ENV MPLCONFIGDIR=/tmp/matplotlib IPYTHONDIR=/tmp/ipython
USER arena
EXPOSE 7860
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/health',timeout=3)"
ENTRYPOINT ["python", "-m", "tq_arena.server", "--host", "0.0.0.0"]
CMD ["--port", "7860"]
