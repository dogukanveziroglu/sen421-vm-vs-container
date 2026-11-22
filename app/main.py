"""SEN421 Topic 2 benchmark API: identical in the VM, the LXC container and the Docker container."""
import hashlib
import os
import platform
import socket
import sys

from fastapi import FastAPI, Query

app = FastAPI(title="sen421-api")
_SEED = b"sen421-vm-vs-container-benchmark-payload-0123456789abcdefghijklmn"[:64]


@app.get("/health")
async def health():
    """Readiness probe with minimal work (measures platform and network overhead)."""
    return {"status": "ok"}


@app.get("/work")
async def work(n: int = Query(5000, ge=1, le=1_000_000)):
    """CPU-bound endpoint: n chained SHA-256 hashes of a fixed 64-byte seed."""
    h = _SEED
    for _ in range(n):
        h = hashlib.sha256(h).digest()
    return {"n": n, "digest": h.hex()}


def _read(path):
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return None


@app.get("/info")
async def info():
    """Evidence of the runtime environment seen by the application."""
    return {
        "hostname": socket.gethostname(),
        "kernel": platform.release(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "affinity": len(os.sched_getaffinity(0)),
        "cgroup_memory_max": _read("/sys/fs/cgroup/memory.max"),
    }
