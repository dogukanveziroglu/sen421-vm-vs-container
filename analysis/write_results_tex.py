#!/usr/bin/env python3
"""Fill the number-dependent report text (report/parts/results_b.tex and the under-load memory sentence) from results/summary."""
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "results" / "summary"
P = ROOT / "report" / "parts"
j = json.loads((S / "summary.json").read_text())
r = pd.read_csv(S / "rps_closed.csv")
raw = pd.read_csv(ROOT / "results" / "raw" / "rps_closed.csv")
raw = raw[raw.status == "ok"]


def v(t, ep, vus, col="rps_mean"):
    return float(r[(r.target == t) & (r.endpoint == ep) & (r.vus == vus)][col].iloc[0])


h = {t: v(t, "health", 64) for t in ("vm", "lxc", "docker")}
w = {t: v(t, "work", 64) for t in ("vm", "lxc", "docker")}
hp95 = {t: v(t, "health", 64, "lat_p95_ms_mean") for t in h}
hcpu = {t: v(t, "health", 64, "cpu_ms_per_req_mean") for t in h}
wcpu = {t: v(t, "work", 64, "cpu_ms_per_req_mean") for t in h}
peak = {t: r[r.target == t]["mem_max_mib"].max() for t in h}
err256 = raw[(raw.endpoint == "work") & (raw.vus == 256)]["err_rate"].mean() * 100
k6max = (raw["k6_cpu_s"] / raw["duration_s"]).max() / 16 * 100
noise = max(raw["vm101_cpu_s"].max(), raw["vm102_cpu_s"].max()) / raw["duration_s"].min()
wspread = (max(w.values()) - min(w.values())) / max(w.values()) * 100
dec = j["decomposition"]
c = j["cost"]["cloud"]
dens = j["cost"]["density_per_8gib"]
e_pve, e_dk = j["cost"].get("energy_pve", {}), j["cost"].get("energy_desktop", {})
idle = {t: dec["memory_idle_current_mib"][t] for t in h}
ms = pd.read_csv(S / "memory_idle.csv").set_index("target")
host_mib = ms.loc["docker", "ct_current_median"] - ms.loc["docker", "current_median"]
dens_host = int((8 * 1024 - host_mib) // ms.loc["docker", "current_median"])

mem_load = (f"Under load the charge hardly changed: the peak during the throughput tests was {peak['vm']:.0f}~MiB for the VM, "
            f"{peak['lxc']:.0f}~MiB for LXC and {peak['docker']:.0f}~MiB for Docker, so the API's own memory is small and "
            "the differences come from what each platform keeps resident.")
a = (P / "results_a.tex").read_text()
if "%%MEM_LOAD%%" in a:
    (P / "results_a.tex").write_text(a.replace("%%MEM_LOAD%%", mem_load))

energy = ("The RAPL package energy counters of both CPUs wrap at about 65.5~kJ and were read only at the start and the end of "
          f"the {e_pve.get('hours', 0.78):.2f}~h measurement window, so the number of wraps, and with it the measured energy, is "
          "ambiguous. Using the package power observed afterwards (about 35--60~W for the node and 50~W for the desktop) and a "
          "generous 100~W and 200~W for the whole machines over one hour of building and measuring gives at most 0.3~kWh, about "
          "1~TRY (0.02~USD) at the EPDK household tariff~\\cite{epdk_tariff} and the TCMB rate~\\cite{tcmb_rate}. ")
fr = c["fargate_rightsized"]
text = rf"""\textbf{{Throughput and latency.}} Fig.~\ref{{fig:rps}} shows the closed-model results. On the minimal \texttt{{/health}}
endpoint, where each request costs little more than the network path and the HTTP stack, the LXC and Docker containers
served {h['lxc']:,.0f} and {h['docker']:,.0f} requests per second at 64 virtual users and the VM {h['vm']:,.0f}, which is
{(1 - h['vm'] / h['lxc']) * 100:.0f}\,\% fewer than LXC. The VM's 95th-percentile latency was {hp95['vm']:.1f}~ms against
{hp95['lxc']:.1f}~ms for LXC and {hp95['docker']:.1f}~ms for Docker, and it needed {hcpu['vm']:.3f}~ms of CPU time per request
in its cgroup against {hcpu['lxc']:.3f}~ms for LXC: virtual network I/O costs CPU time that the containers do not pay. On
the CPU-bound \texttt{{/work}} endpoint all three were within {wspread:.1f}\,\% of each other ({w['vm']:.0f}, {w['lxc']:.0f} and
{w['docker']:.0f} requests per second; {wcpu['vm']:.2f}, {wcpu['lxc']:.2f} and {wcpu['docker']:.2f}~ms of CPU per request), which
confirms that hardware-assisted virtualization runs guest code at nearly native speed. At 256 virtual users the
CPU-bound endpoint was overloaded on every platform: throughput stayed flat and {err256:.1f}\,\% of the requests exceeded
k6's 10~s timeout, so the comparison uses 64 virtual users. The load generator used at most {k6max:.0f}\,\% of its CPU
threads, and the two other VMs on the node never used more than {noise:.2f} of a CPU core during a run.

\begin{{figure}}[t]
\centering
\includegraphics[width=\columnwidth]{{\figdir/throughput.pdf}}
\caption{{Throughput (top) and 95th-percentile latency (bottom, log scale) against the number of k6 virtual users for
the minimal \texttt{{/health}} endpoint (left) and the CPU-bound \texttt{{/work}} endpoint (right); mean and standard
deviation of three 30-second runs.}}
\label{{fig:rps}}
\end{{figure}}

\subsection{{Cost Results}}
No cloud resources were used, so the actual cost of the experiments is electricity only. {energy}Table~\ref{{tab:cost}}
maps the alternatives to AWS on-demand prices in eu-central-1, the closest large region with both
services~\cite{{aws_ec2_pricing,aws_fargate_pricing}} (accessed on 27 November 2026). A t3.small VM with 2 vCPUs and 2~GiB
costs {c['vm_t3_small_low_util']:.2f}~USD per month. The Docker container's measured peak of {peak['docker']:.0f}~MiB fits
the smallest Fargate task ({fr['vcpu']:g} vCPU, {fr['gb']:g}~GB), which costs {fr['usd_month']:.2f}~USD per month for light,
bursty traffic. When both are kept busy on two vCPUs, the burstable VM's surplus credits raise it to
{c['vm_t3_small_full_load']:.2f}~USD, while a 2-vCPU Fargate task costs {c['fargate_2vcpu_4gb']:.2f}~USD. On a host of
the operator's own, the measured idle footprints fit {dens['vm']} VMs, {dens['lxc']} LXC containers or {dens['docker']} Docker
containers into 8~GiB of memory ({dens_host} Docker containers if the {host_mib:.0f}~MiB Docker host container is counted).

\input{{\tabdir/cost.tex}}

\subsection{{Comparison of Alternatives}}
Table~\ref{{tab:compare}} puts the alternatives side by side. Docker is the best on startup and density: the
fastest start and the smallest memory charge ({idle['docker']:.0f}~MiB) and download; on the light endpoint its throughput
is second only to LXC ({(1 - h['docker'] / h['lxc']) * 100:.0f}\,\% lower). LXC keeps a complete userland at twice Docker's memory and about eight
times its startup time, with similar throughput ({(h['lxc'] / h['docker'] - 1) * 100:.0f}\,\% more than Docker on \texttt{{/health}}). The VM is the slowest to start, needs six times Docker's memory and serves
{(1 - h['vm'] / h['lxc']) * 100:.0f}\,\% fewer requests than LXC and {(1 - h['vm'] / h['docker']) * 100:.0f}\,\% fewer than Docker on the minimal
endpoint, but it is the only
alternative with its own kernel. The decomposition answers the research question: of the {dec['startup_S1_s']['gap_vm_docker']:.1f}~s
startup gap between the VM and Docker, {dec['startup_S1_s']['hypervisor_kernel_share'] * 100:.0f}\,\% comes from the
hypervisor path (VM~$\rightarrow$~LXC) and {dec['startup_S1_s']['userland_share'] * 100:.0f}\,\% from the operating-system
userland (LXC~$\rightarrow$~Docker); of the {dec['memory_idle_current_mib']['gap_vm_docker']:.0f}~MiB memory gap,
{dec['memory_idle_current_mib']['hypervisor_kernel_share'] * 100:.0f}\,\% comes from the hypervisor path
({dec['memory_idle_anon_mib']['hypervisor_kernel_share'] * 100:.0f}\,\% of the working-set gap).

\input{{\tabdir/compare.tex}}
"""
(P / "results_b.tex").write_text(text)
print("results_b.tex written;", {"health64": h, "work64": w, "err256": round(err256, 2), "k6max": round(k6max, 1), "noise_core": round(noise, 3)})
