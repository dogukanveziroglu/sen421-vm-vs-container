#!/bin/sh
# Build /opt/sen421-api once inside ubuntu:26.04 with uv: standalone CPython + venv + pinned deps + app.
# The same tarball is installed in the VM, the LXC container and the Docker image (bit-identical runtime).
set -eu
cd "$(dirname "$0")/.."
BASE_IMAGE="${BASE_IMAGE:?set BASE_IMAGE to ubuntu:26.04@sha256:...}"
OUT="$PWD/.work/bundle"
mkdir -p "$OUT"
docker --context default run --rm \
  -v "$HOME/.local/bin/uv:/usr/local/bin/uv:ro" -v "$PWD/app:/src/app:ro" -v "$OUT:/out" \
  -e UV_PYTHON_INSTALL_DIR=/opt/sen421-api/python -e UV_CACHE_DIR=/tmp/uvcache -e UV_LINK_MODE=copy \
  "$BASE_IMAGE" sh -euc '
    uv python install 3.14
    PY=$(uv python find 3.14)
    uv venv --python "$PY" /opt/sen421-api/venv
    uv pip install --python /opt/sen421-api/venv/bin/python fastapi "uvicorn[standard]"
    uv pip freeze --python /opt/sen421-api/venv/bin/python > /out/requirements.lock
    cp -r /src/app /opt/sen421-api/app
    /opt/sen421-api/venv/bin/python -c "import sys, fastapi, uvicorn, uvloop, httptools; print(sys.version.split()[0], fastapi.__version__, uvicorn.__version__)" > /out/runtime-versions.txt
    tar -C / -czf /out/sen421-runtime.tar.gz opt/sen421-api
  '
cp app/../bench/guest/install_app.sh app/../bench/guest/sen421-api.service "$OUT/"
cp container/Dockerfile "$OUT/Dockerfile"
sha256sum "$OUT/sen421-runtime.tar.gz" > "$OUT/sen421-runtime.sha256"
