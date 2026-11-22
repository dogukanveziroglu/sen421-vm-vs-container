# Same bit-identical runtime as the VM and the LXC container (built once with uv, see bench/build_runtime.sh).
ARG BASE=ubuntu:26.04
FROM ${BASE}
ADD sen421-runtime.tar.gz /
RUN useradd --system --no-create-home --shell /usr/sbin/nologin sen421
USER sen421
WORKDIR /opt/sen421-api/app
EXPOSE 8080
CMD ["/opt/sen421-api/venv/bin/uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "2", "--loop", "uvloop", "--http", "httptools", "--no-access-log", "--log-level", "warning"]
