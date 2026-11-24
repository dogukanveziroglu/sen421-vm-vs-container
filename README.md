# VM, System Container or Application Container? — SEN421 Topic 2

Course project for **SEN421 Cloud Architecture and Services (Fall 2026), Topic 2: Virtual Machines vs. Containers
(Part A, hands-on)**. The same Python web API runs on one bare-metal Proxmox VE node as

- a **KVM virtual machine** (Ubuntu 26.04 cloud image),
- an **LXC system container** (Ubuntu 26.04 template), and
- a **Docker application container** (`ubuntu:26.04` base, running inside an unprivileged LXC host),

each with 2 vCPUs pinned to the same host CPUs and 2 GiB of memory. The study measures image size, startup time,
memory use, requests per second and latency, and decomposes the VM–Docker gap into the part caused by the hypervisor
and guest kernel (VM → LXC) and the part caused by the full operating-system userland (LXC → Docker).

## Key results (median startup, mean throughput at 64 virtual users)

| | VM (KVM) | LXC | Docker |
|---|---|---|---|
| Warm start to first HTTP 200 | 11.05 s | 4.03 s | 0.52 s |
| New instance from golden image | 14.05 s | 5.32 s | 0.52 s |
| Idle memory charged on the host | 846 MiB | 273 MiB | 138 MiB |
| `/health` throughput | 26,346 req/s | 38,116 req/s | 35,958 req/s |
| `/work` (CPU-bound) throughput | 559 req/s | 576 req/s | 571 req/s |

About two thirds of the startup gap and four fifths of the memory gap come from the hypervisor path. Disabling the
SeaBIOS boot menu and GRUB shortens the VM's warm start from 11.13 s to 8.03 s.

The dataset contains 45 startup runs and 54 throughput runs. CPU time per request comes from the target cgroup.
The recorded `host_cpu_util` column double-counts guest CPU time on the VM. The start and end readings of the
RAPL energy counters leave the number of wraps unknown, so the report estimates electricity use. The disk sizes
reported by LVM for linked clones include blocks shared with their templates.

## Repository layout

| Path | Content |
|---|---|
| `app/` | The measured API (FastAPI: `/health`, `/work?n=`, `/info`) and its locked dependencies |
| `bench/build_runtime.sh` | Builds one bit-identical runtime (standalone CPython 3.14.9 + venv + app) with `uv` |
| `container/Dockerfile` | Docker image with the same runtime |
| `bench/deploy/` | Creates the VM, LXC and Docker-host guests on Proxmox VE with `qm` and `pct` |
| `bench/harness.py` | All measurements (image size, startup S0–S3, memory, closed-model throughput); resume-safe |
| `bench/boot_variants.py` | Follow-up experiment on the VM boot chain |
| `bench/k6/closed.js` | k6 load-test script |
| `analysis/` | Statistics, figures, LaTeX tables and the number-dependent report text |
| `results/raw/` | Raw measurements (CSV, k6 JSON summaries, systemd-analyze outputs) |
| `results/summary/`, `results/figures/`, `results/tables/` | Derived results |
| `results/meta/`, `results/evidence/` | Versions, resource-parity evidence, console output |
| `report/` | IEEE conference report (LaTeX) |
| `slides/` | Presentation slides (Beamer) |

## Reproduce

Requirements: a Proxmox VE node reachable over SSH, a separate Linux machine with Docker, `uv`, k6 and TeX Live.
Host names, addresses and IDs are set in `bench/deploy/env.sh` and at the top of `bench/harness.py`.

```bash
BASE_IMAGE=ubuntu:26.04@sha256:<digest> bench/build_runtime.sh   # runtime bundle and Docker image context
bench/deploy/deploy_vm.sh && bench/deploy/deploy_lxc_docker.sh     # guests on Proxmox VE
uv venv .venv && uv pip install pandas numpy scipy matplotlib pyyaml
.venv/bin/python bench/harness.py all                              # all measurements (about 50 minutes)
.venv/bin/python analysis/analyze.py && .venv/bin/python analysis/write_results_tex.py
cd report && latexmk -pdf main.tex                                 # report
cd ../slides && latexmk -pdf slides.tex                            # slides
```

No credentials are stored in this repository; the guests are reached with SSH keys kept outside it.
