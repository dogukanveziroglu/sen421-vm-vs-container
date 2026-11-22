# SEN421 — Konu 2: Virtual Machines vs. Containers

SEN421 (Cloud Architecture and Services, Fall 2026) dönem projesi için çalışma klasörü.
Konu 2: aynı uygulamayı bir sanal makinede (VM) ve bir Docker container'da çalıştırıp image boyutu, açılış
süresi, bellek kullanımı ve saniyedeki istek sayısını ölçmek; farkları hypervisor ve paylaşılan kernel ile açıklamak.

Kaynak PDF: `~/SEN421_Cloud_Project_Guidelines_Fall2026.pdf`

> Bu klasördeki araştırma notları bir AI aracı (Claude) ile hazırlandı. Raporun AI Assistance Declaration
> bölümünde beyan edilmeli; kaynaklar ve sayılar resmi kaynaklardan bizzat doğrulanmalı.

## Kod, veri ve rapor (hızlandırılmış yürütme, 2026-11-27)

| Yol | Ne var |
|---|---|
| `app/main.py`, `app/requirements.lock` | Ölçülen API (FastAPI; `/health`, `/work?n=`, `/info`) ve kilitli bağımlılıklar |
| `bench/build_runtime.sh` | `uv` ile tek, bit bit aynı çalışma ortamı (CPython 3.14.9 + venv + uygulama) üretir |
| `container/Dockerfile` | Aynı çalışma ortamını `ubuntu:26.04` üzerine koyan Docker image'ı |
| `bench/deploy/*.sh` | Proxmox'ta VM 9000/9001, LXC 9100/9101 ve Docker host CT 9201'i kurar |
| `bench/harness.py` | Tüm ölçümler (image boyutu, açılış S0–S3, bellek, kapalı model RPS, enerji); kaldığı yerden devam eder |
| `bench/k6/closed.js` | k6 yük testi betiği |
| `analysis/analyze.py` | Ham veriden istatistik, figür ve LaTeX tabloları üretir |
| `results/raw/`, `results/summary/`, `results/figures/`, `results/tables/`, `results/meta/` | Ham ölçümler, özetler, figürler, tablolar, sürüm ve eşitlik kanıtları |
| `report/main.tex` | IEEE formatında rapor (`latexmk -pdf main.tex`) |

Tekrar üretmek için: `bench/build_runtime.sh` → `bench/deploy/deploy_vm.sh` ve `bench/deploy/deploy_lxc_docker.sh` →
`.venv/bin/python bench/harness.py all` → `.venv/bin/python analysis/analyze.py` → `cd report && latexmk -pdf main.tex`.
