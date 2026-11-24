#!/usr/bin/env python3
"""Deterministic analysis: results/raw -> results/summary/*.csv, results/figures/*, results/tables/*.tex, SUMMARY.md, COST.md."""
import json
import math
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RAW, SUM, FIG, TAB = (ROOT / "results" / d for d in ("raw", "summary", "figures", "tables"))
for d in (SUM, FIG, TAB):
    d.mkdir(parents=True, exist_ok=True)
ORDER = ["vm", "lxc", "docker"]
LABEL = {"vm": "VM (KVM)", "lxc": "LXC", "docker": "Docker"}
COLOR = {"vm": "#257de0", "lxc": "#f47230", "docker": "#00b894"}       # validated categorical palette (fixed order)
MIB = 2 ** 20
# Prices (accessed 2026-11-27): AWS eu-central-1 on-demand, EPDK tariff, TCMB rate.
EC2_T3_SMALL_H = 0.0240
T3_SURPLUS_VCPU_H = 0.05
T3_BASELINE = 0.20
FARGATE_VCPU_H = 0.04656
FARGATE_GB_H = 0.00511
HOURS_MONTH = 730
TRY_PER_KWH = 3.238
TRY_PER_USD = 50.6777
FARGATE_SIZES = [(0.25, m) for m in (0.5, 1, 2)] + [(0.5, m) for m in (1, 2, 3, 4)] + \
                [(1, m) for m in range(2, 9)] + [(2, m) for m in range(4, 17)]

plt.rcParams.update({
    "font.size": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
    "font.family": "serif", "font.serif": ["Nimbus Roman", "Times New Roman", "DejaVu Serif"],
    "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": "#e6e6e6", "grid.linewidth": 0.5, "axes.axisbelow": True, "axes.edgecolor": "#888888",
    "xtick.color": "#444444", "ytick.color": "#444444", "axes.labelcolor": "#222222", "lines.linewidth": 1.5,
})


def summarize(x):
    x = np.asarray(list(x), float)
    n = len(x)
    if n == 0:
        return {"n": 0, "mean": np.nan, "std": np.nan, "median": np.nan, "min": np.nan, "max": np.nan, "ci95": np.nan}
    std = x.std(ddof=1) if n > 1 else 0.0
    ci = stats.t.ppf(0.975, n - 1) * std / math.sqrt(n) if n > 1 else 0.0
    return {"n": n, "mean": x.mean(), "std": std, "median": float(np.median(x)), "min": x.min(), "max": x.max(), "ci95": ci}


def load(name):
    p = RAW / name
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_csv(p)
    return df[df["status"] == "ok"] if "status" in df.columns else df


def span_s(text):
    """Parse a systemd time span such as '1min 2.5s', '787ms', '3.163s' into seconds."""
    total = 0.0
    for val, unit in re.findall(r"([\d.]+)\s*(min|ms|us|s)\b", text):
        total += float(val) * {"min": 60, "s": 1, "ms": 1e-3, "us": 1e-6}[unit]
    return total


def parse_boot(path):
    txt = path.read_text()
    out = {}
    first = txt.splitlines()[0] if txt else ""
    for part in first.replace("Startup finished in", "").split("+"):
        m = re.search(r"\((firmware|loader|kernel|initrd|userspace)\)", part)
        if m:
            out[m.group(1)] = span_s(part.split("(")[0])
    m = re.search(r"sen421-api\.service @([^\s+]+(?:\s[\d.]+s)?)", txt)
    if m:
        out["app_unit_at"] = span_s(m.group(1))
    return out


def fmt(v, nd=2):
    return "--" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{nd}f}"


def bar_labels(ax, bars, values, fmtstr="{:.2f}", log=False):
    for b, v in zip(bars, values):
        if v is None or math.isnan(v):
            continue
        y = b.get_height()
        ax.annotate(fmtstr.format(v), (b.get_x() + b.get_width() / 2, y), xytext=(0, 2), textcoords="offset points",
                    ha="center", va="bottom", fontsize=6, color="#222222")


def main():
    summary = {}
    # ------------------------------------------------------------ startup
    st = load("startup.csv")
    startup = pd.DataFrame()
    if not st.empty:
        rows = [{"target": t, "scenario": s, **summarize(g["t_ready_ms"] / 1000)} for (t, s), g in st.groupby(["target", "scenario"])]
        startup = pd.DataFrame(rows)
        startup.to_csv(SUM / "startup.csv", index=False)
        ctrl = st.groupby("target")["ctrl_overhead_ms"].median().to_dict()
        summary["ctrl_overhead_ms_median"] = ctrl
        if "clone_ms" in st.columns:
            summary["clone_s_median"] = (st[st.scenario == "S3"].groupby("target")["clone_ms"].median() / 1000).to_dict()

    def sval(t, s, key="median"):
        r = startup[(startup.target == t) & (startup.scenario == s)] if not startup.empty else startup
        return float(r[key].iloc[0]) if len(r) else float("nan")

    # ------------------------------------------------------------ boot breakdown (S1)
    boot_rows = []
    for p in sorted((RAW / "boot").glob("*-S1-r*.txt")):
        target, _, rep = p.stem.split("-")
        b = parse_boot(p)
        rep_n = int(rep[1:])
        tr = st[(st.target == target) & (st.scenario == "S1") & (st.rep == rep_n)]["t_ready_ms"]
        if tr.empty or "app_unit_at" not in b:
            continue
        total = float(tr.iloc[0]) / 1000
        app = sval(target, "S0")
        row = {"target": target, "rep": rep_n, "total": total, "app_start": app,
               "userspace_to_app": b["app_unit_at"], "kernel": b.get("kernel", 0.0), "initrd": b.get("initrd", 0.0)}
        row["platform_start"] = total - row["kernel"] - row["initrd"] - row["userspace_to_app"] - app
        boot_rows.append(row)
    if not st.empty:   # Docker has no boot log: platform start = S1 - S0 (container creation), API start = S0
        app_dk = sval("docker", "S0")
        for _, r in st[(st.target == "docker") & (st.scenario == "S1")].iterrows():
            tot = float(r["t_ready_ms"]) / 1000
            boot_rows.append({"target": "docker", "rep": int(r["rep"]), "total": tot, "app_start": app_dk,
                              "userspace_to_app": 0.0, "kernel": 0.0, "initrd": 0.0, "platform_start": tot - app_dk})
    boot = pd.DataFrame(boot_rows)
    if not boot.empty:
        boot.to_csv(SUM / "boot_breakdown_runs.csv", index=False)
        bmean = boot.groupby("target")[["platform_start", "kernel", "initrd", "userspace_to_app", "app_start", "total"]].mean()
        bmean.to_csv(SUM / "boot_breakdown_mean.csv")
        summary["boot_breakdown_mean_s"] = bmean.round(3).to_dict(orient="index")

    # ------------------------------------------------------------ follow-up: VM boot-chain variants
    bv = load("boot_variants.csv")
    if not bv.empty:
        rows = []
        for var, g in bv.groupby("variant"):
            ph = [parse_boot(RAW / "boot" / f"vm-{var}-r{int(r)}.txt") for r in g["rep"]]
            r = {"variant": var, **summarize(g["t_ready_ms"] / 1000), "qm_start_return_s": (g["qm_start_return_ms"] / 1000).mean(),
                 "kernel_s": np.mean([x.get("kernel", np.nan) for x in ph]), "initrd_s": np.mean([x.get("initrd", np.nan) for x in ph]),
                 "userspace_to_app_s": np.mean([x.get("app_unit_at", np.nan) for x in ph])}
            r["pre_kernel_s"] = r["mean"] - r["kernel_s"] - r["initrd_s"] - r["userspace_to_app_s"] - sval("vm", "S0")
            rows.append(r)
        bvs = pd.DataFrame(rows).set_index("variant").reindex(["default", "menu_off", "direct_kernel"]).reset_index()
        bvs.to_csv(SUM / "boot_variants.csv", index=False)
        summary["boot_variants"] = bvs.round(3).to_dict(orient="records")
        lab = {"default": "Proxmox default", "menu_off": "Boot menu off", "direct_kernel": "+ direct kernel boot"}
        tl = [r"\begin{table}[t]", r"\caption{VM Warm Start With Boot-Chain Changes (s; ready: mean $\pm$ sd of 3 runs)}", r"\label{tab:bootvar}",
              r"\centering", r"\footnotesize", r"\setlength{\tabcolsep}{4pt}", r"\begin{tabular}{@{}lrrr@{}}", r"\toprule",
              r"Configuration & Ready (s) & Pre-kernel (s) & Kernel+initrd (s) \\", r"\midrule"]
        for _, r in bvs.iterrows():
            tl.append(f"{lab[r['variant']]} & {r['mean']:.2f} $\\pm$ {r['std']:.2f} & {r['pre_kernel_s']:.2f} & {r['kernel_s'] + r['initrd_s']:.2f} \\\\")
        tl += [r"\bottomrule", r"\end{tabular}",
               r"\\[2pt]\parbox{0.95\columnwidth}{\scriptsize The \texttt{qm start} command returned after " + f"{(bv.qm_start_return_ms / 1000).min():.2f}--{(bv.qm_start_return_ms / 1000).max():.2f}" +
               r"~s in every run. Pre-kernel = ready time minus the systemd-measured kernel, initrd and userspace phases and the API start.}",
               r"\end{table}"]
        (TAB / "boot_variants.tex").write_text("\n".join(tl) + "\n")

    # ------------------------------------------------------------ memory (idle)
    mem = load("memory_idle.csv")
    memsum = pd.DataFrame()
    if not mem.empty:
        rows = []
        for t, g in mem.groupby("target"):
            r = {"target": t}
            for col in ("current", "anon", "file", "kernel"):
                for k, v in summarize(g[col] / MIB).items():
                    r[f"{col}_{k}"] = v
            if t == "docker":
                for k, v in summarize(g["ct_current"] / MIB).items():
                    r[f"ct_current_{k}"] = v
            if t == "vm":
                for k, v in summarize(g["qemu_pss_kb"] / 1024).items():
                    r[f"qemu_pss_{k}"] = v
                r["ksm_merging_pages_max"] = g["ksm_merging_pages"].max()
            rows.append(r)
        memsum = pd.DataFrame(rows)
        memsum.to_csv(SUM / "memory_idle.csv", index=False)

    def mval(t, col="current_median"):
        r = memsum[memsum.target == t] if not memsum.empty else memsum
        return float(r[col].iloc[0]) if len(r) and col in r else float("nan")

    # ------------------------------------------------------------ throughput (closed model)
    rps = load("rps_closed.csv")
    rpssum = pd.DataFrame()
    if not rps.empty:
        rows = []
        for (t, ep, v), g in rps.groupby(["target", "endpoint", "vus"]):
            r = {"target": t, "endpoint": ep, "vus": v, "n": len(g)}
            for col in ("rps", "lat_med_ms", "lat_p95_ms", "lat_p99_ms", "cpu_ms_per_req"):   # exclude host_cpu_util because VM guest CPU time is counted twice
                s = summarize(g[col])
                r[f"{col}_mean"], r[f"{col}_std"] = s["mean"], s["std"]
            r["mem_max_mib"] = g["mem_max"].max() / MIB
            r["err_rate_max"] = g["err_rate"].max()
            r["k6_util_max"] = (g["k6_cpu_s"] / g["duration_s"]).max() / 16
            rows.append(r)
        rpssum = pd.DataFrame(rows).sort_values(["endpoint", "target", "vus"])
        rpssum.to_csv(SUM / "rps_closed.csv", index=False)

    def rval(t, ep, v, col="rps_mean"):
        if rpssum.empty:
            return float("nan")
        r = rpssum[(rpssum.target == t) & (rpssum.endpoint == ep) & (rpssum.vus == v)]
        return float(r[col].iloc[0]) if len(r) else float("nan")

    # ------------------------------------------------------------ decomposition
    dec = {}
    for metric, getter in (("startup_S1_s", lambda t: sval(t, "S1")), ("memory_idle_current_mib", lambda t: mval(t)),
                           ("memory_idle_anon_mib", lambda t: mval(t, "anon_median"))):
        vm, lx, dk = (getter(t) for t in ORDER)
        gap = vm - dk
        dec[metric] = {"vm": vm, "lxc": lx, "docker": dk, "gap_vm_docker": gap,
                       "hypervisor_kernel_part": vm - lx, "userland_part": lx - dk,
                       "hypervisor_kernel_share": (vm - lx) / gap if gap else float("nan"),
                       "userland_share": (lx - dk) / gap if gap else float("nan")}
    summary["decomposition"] = dec

    # ------------------------------------------------------------ cost
    cost = {}
    en = load("energy.csv")
    if not en.empty and {"start", "end"} <= set(en["tag"]):
        for host, g in en.groupby("host"):
            s, e = g[g.tag == "start"].iloc[0], g[g.tag == "end"].iloc[-1]
            d = int(e.energy_uj) - int(s.energy_uj)
            if d < 0:
                d += int(s.max_range_uj)
            kwh = d / 1e6 / 3.6e6
            cost[f"energy_{host}"] = {"valid": False, "note": "Start and end RAPL readings leave the number of counter wraps unknown.",
                                      "joules": d / 1e6, "kwh": kwh, "hours": (int(e.t_ns) - int(s.t_ns)) / 3.6e12,
                                      "try": kwh * TRY_PER_KWH, "usd": kwh * TRY_PER_KWH / TRY_PER_USD}
    peak_dk = rpssum[rpssum.target == "docker"]["mem_max_mib"].max() if not rpssum.empty else float("nan")
    need_gb = (peak_dk * 1.25) / 1024 if not math.isnan(peak_dk) else 0.5
    small = next(((c, m) for c, m in FARGATE_SIZES if m >= need_gb), (0.25, 0.5))
    fg = lambda c, m: (c * FARGATE_VCPU_H + m * FARGATE_GB_H) * HOURS_MONTH  # noqa: E731
    cost["cloud"] = {
        "vm_t3_small_low_util": EC2_T3_SMALL_H * HOURS_MONTH,
        "vm_t3_small_full_load": (EC2_T3_SMALL_H + 2 * (1 - T3_BASELINE) * T3_SURPLUS_VCPU_H) * HOURS_MONTH,
        "fargate_rightsized": {"vcpu": small[0], "gb": small[1], "usd_month": fg(*small), "peak_mem_mib": peak_dk},
        "fargate_2vcpu_4gb": fg(2, 4),
    }
    host_gib = 8 * 1024
    cost["density_per_8gib"] = {t: (math.floor(host_gib / mval(t)) if mval(t) == mval(t) and mval(t) > 0 else None) for t in ORDER}
    summary["cost"] = cost
    (SUM / "summary.json").write_text(json.dumps(summary, indent=2, default=float))

    # ------------------------------------------------------------ figures
    if not startup.empty:
        scen = [("S0", "App start\n(OS running)"), ("S1", "Start\n(warm cache)"), ("S2", "Start\n(cold cache)"), ("S3", "New instance\n(clone + start)")]
        fig, ax = plt.subplots(figsize=(3.5, 2.35))
        w = 0.26
        for i, t in enumerate(ORDER):
            xs, ys, es = [], [], []
            for j, (s, _) in enumerate(scen):
                m, sd = sval(t, s, "mean"), sval(t, s, "std")
                if not math.isnan(m):
                    xs.append(j + (i - 1) * w)
                    ys.append(m)
                    es.append(sd)
            bars = ax.bar(xs, ys, w * 0.92, yerr=es, color=COLOR[t], label=LABEL[t], error_kw={"elinewidth": 0.8, "capsize": 1.5})
            bar_labels(ax, bars, ys, "{:.2f}")
        ax.set_yscale("log")
        ax.set_ylim(0.1, 60)
        ax.set_xticks(range(len(scen)))
        ax.set_xticklabels([s[1] for s in scen])
        ax.set_ylabel("Time to first HTTP 200 (s, log scale)")
        ax.legend(ncol=3, loc="upper left", frameon=False, bbox_to_anchor=(0, 1.13))
        fig.tight_layout()
        fig.savefig(FIG / "startup.pdf")
        fig.savefig(FIG / "startup.png", dpi=300)
        plt.close(fig)
    if not boot.empty:
        seg = [("platform_start", "Platform (VMM, firmware, loader; container setup)", "#9a9a9a"),
               ("kernel", "Guest kernel", "#1757ac"), ("initrd", "Guest initrd", "#6aabf1"),
               ("userspace_to_app", "systemd userspace until API unit", "#f2a600"), ("app_start", "API process start", "#008a17")]
        bm = boot.groupby("target")[[s[0] for s in seg]].mean()
        names = [t for t in ORDER if t in bm.index]
        fig, ax = plt.subplots(figsize=(3.5, 2.05))
        fig.subplots_adjust(left=0.19, right=0.97, top=0.98, bottom=0.47)
        left = np.zeros(len(names))
        for key, lab, colr in seg:
            vals = np.array([max(0.0, bm.loc[t, key]) for t in names])
            ax.barh(range(len(names)), vals, left=left, color=colr, label=lab, edgecolor="white", linewidth=0.8, height=0.62)
            for k, (v, l0) in enumerate(zip(vals, left)):
                if v >= 0.75:
                    ax.text(l0 + v / 2, k, f"{v:.1f}", ha="center", va="center", fontsize=6, color="white")
            left += vals
        for k, tot in enumerate(left):
            ax.text(tot + 0.12, k, f"{tot:.2f} s", va="center", fontsize=6.5, color="#222222")
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels([LABEL[t] for t in names])
        ax.invert_yaxis()
        ax.set_xlabel("Mean warm start (S1) split by phase (s)")
        ax.set_xlim(0, max(left) * 1.17)
        ax.grid(axis="y", visible=False)
        h, l = ax.get_legend_handles_labels()
        fig.legend(h, l, loc="lower center", ncol=2, fontsize=5.6, frameon=False, bbox_to_anchor=(0.5, 0.0), columnspacing=0.8, handlelength=1.0)
        fig.savefig(FIG / "boot_breakdown.pdf")
        fig.savefig(FIG / "boot_breakdown.png", dpi=300)
        plt.close(fig)
    if not memsum.empty:
        fig, ax = plt.subplots(figsize=(3.5, 2.1))
        names = [t for t in ORDER if t in set(memsum.target)]
        x = np.arange(len(names))
        anon = np.array([mval(t, "anon_median") for t in names])
        file_ = np.array([mval(t, "file_median") for t in names])
        other = np.array([max(0.0, mval(t) - mval(t, "anon_median") - mval(t, "file_median")) for t in names])
        b1 = ax.bar(x, anon, 0.55, color=[COLOR[t] for t in names], edgecolor="white", linewidth=0.8, label="Anonymous (working set)")
        ax.bar(x, file_, 0.55, bottom=anon, color=[COLOR[t] for t in names], alpha=0.45, edgecolor="white", linewidth=0.8, hatch="////", label="Page cache (file)")
        ax.bar(x, other, 0.55, bottom=anon + file_, color="#bbbbbb", edgecolor="white", linewidth=0.8, label="Kernel and other")
        tot = anon + file_ + other
        for k, v in enumerate(tot):
            ax.text(x[k], v + 15, f"{v:.0f} MiB", ha="center", fontsize=6.5)
        if not rpssum.empty:
            for k, t in enumerate(names):
                pk = rpssum[rpssum.target == t]["mem_max_mib"].max()
                ax.plot([x[k] - 0.36], [pk], marker="D", markersize=4, color="#222222", linestyle="none",
                        label="Peak under load" if k == 0 else None)
        if "docker" in names and "ct_current_median" in memsum.columns:
            k = names.index("docker")
            ct = mval("docker", "ct_current_median")
            ax.bar([x[k] + 0.40], [ct], 0.18, color="white", edgecolor="#00b894", linewidth=0.8, hatch="...",
                   label="Docker host CT total (with dockerd)")
            ax.text(x[k] + 0.40, ct + 15, f"{ct:.0f}", ha="center", fontsize=6, color="#555555")
        ax.set_xticks(x)
        ax.set_xticklabels([LABEL[t] for t in names])
        ax.set_ylabel("Host memory charged (MiB)")
        ax.legend(fontsize=6, frameon=False, loc="upper right")
        fig.tight_layout()
        fig.savefig(FIG / "memory.pdf")
        fig.savefig(FIG / "memory.png", dpi=300)
        plt.close(fig)
    if not rpssum.empty:
        from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
        eps = [e for e in ("health", "work") if e in set(rpssum.endpoint)]
        fig, axes = plt.subplots(2, len(eps), figsize=(3.5, 3.15), sharex=True)
        axes = np.atleast_2d(axes).reshape(2, len(eps))
        fig.subplots_adjust(left=0.15, right=0.985, top=0.86, bottom=0.13, wspace=0.42, hspace=0.22)
        for c, ep in enumerate(eps):
            for t in ORDER:
                d = rpssum[(rpssum.target == t) & (rpssum.endpoint == ep)].sort_values("vus")
                if d.empty:
                    continue
                axes[0, c].errorbar(d.vus, d.rps_mean, yerr=d.rps_std, color=COLOR[t], marker="o", markersize=3.5, capsize=1.5, label=LABEL[t])
                axes[1, c].errorbar(d.vus, d.lat_p95_ms_mean, yerr=d.lat_p95_ms_std, color=COLOR[t], marker="o", markersize=3.5, capsize=1.5)
            axes[0, c].set_title(f"/{ep}" + (" (CPU-bound)" if ep == "work" else " (minimal)"), fontsize=7.5)
            axes[1, c].set_xscale("log", base=2)
            axes[1, c].set_xticks([16, 64, 256])
            axes[1, c].set_xticklabels(["16", "64", "256"])
            axes[1, c].set_xlabel("Virtual users")
            axes[0, c].set_ylim(bottom=0)
            axes[1, c].set_yscale("log")
            axes[1, c].yaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
            axes[1, c].yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
            axes[1, c].yaxis.set_minor_formatter(NullFormatter())
        if "health" in eps:
            axes[0, eps.index("health")].yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:g}k"))
        axes[0, 0].set_ylabel("Throughput (req/s)")
        axes[1, 0].set_ylabel("p95 latency (ms)")
        h, l = axes[0, 0].get_legend_handles_labels()
        fig.legend(h, l, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.55, 1.0), fontsize=7)
        fig.savefig(FIG / "throughput.pdf")
        fig.savefig(FIG / "throughput.png", dpi=300)
        plt.close(fig)

    # ------------------------------------------------------------ tables
    if not startup.empty and not memsum.empty and not rpssum.empty:
        c = cost["cloud"]
        usd = {"vm": f"{c['vm_t3_small_low_util']:.2f}", "lxc": "--", "docker": f"{c['fargate_rightsized']['usd_month']:.2f}"}
        lines = [r"\begin{table*}[t]", r"\caption{Comparison of Alternatives (startup and idle memory: median; throughput: mean $\pm$ standard deviation; p95: mean)}",
                 r"\label{tab:compare}", r"\centering", r"\footnotesize",
                 r"\begin{tabular}{@{}lrrrrrrrrr@{}}", r"\toprule",
                 r"Alternative & S1 start (s) & S2 cold (s) & S3 new (s) & S0 app (s) & Idle mem. (MiB) & /health req/s & /work req/s & p95 /health (ms) & USD/mo$^{\dagger}$ \\",
                 r"\midrule"]
        for t in ORDER:
            s3 = fmt(sval(t, "S3")) if t != "docker" else fmt(sval(t, "S1")) + r"$^{\ast}$"
            lines.append(f"{LABEL[t]} & {fmt(sval(t, 'S1'))} & {fmt(sval(t, 'S2'))} & {s3} & {fmt(sval(t, 'S0'))} & "
                         f"{fmt(mval(t), 0)} & {fmt(rval(t, 'health', 64), 0)} $\\pm$ {fmt(rval(t, 'health', 64, 'rps_std'), 0)} & "
                         f"{fmt(rval(t, 'work', 64), 0)} $\\pm$ {fmt(rval(t, 'work', 64, 'rps_std'), 0)} & "
                         f"{fmt(rval(t, 'health', 64, 'lat_p95_ms_mean'), 1)} & {usd[t]} \\\\")
        lines += [r"\bottomrule", r"\end{tabular}",
                  r"\\[2pt]\parbox{0.95\textwidth}{\scriptsize Throughput and latency at 64 virtual users. $^{\ast}$For Docker a new instance is a new container from the local image, the same operation as S1. $^{\dagger}$Public-cloud analogue, eu-central-1, 730 h/month: EC2 t3.small for the VM, Fargate right-sized to the measured container footprint for Docker; no direct public-cloud analogue for LXC (Table~\ref{tab:cost}).}",
                  r"\end{table*}"]
        (TAB / "compare.tex").write_text("\n".join(lines) + "\n")
        fr = c["fargate_rightsized"]
        cl = [r"\begin{table}[t]", r"\caption{Monthly Cost Breakdown (USD, 730 h, eu-central-1)}", r"\label{tab:cost}", r"\centering", r"\footnotesize",
              r"\setlength{\tabcolsep}{4pt}", r"\begin{tabular}{@{}lrr@{}}", r"\toprule", r"Cost item & VM: EC2 t3.small & Docker: Fargate \\", r"\midrule",
              f"Compute, light load & {c['vm_t3_small_low_util']:.2f} & {fr['usd_month']:.2f}$^{{a}}$ \\\\",
              f"Compute, 2 vCPUs busy & {c['vm_t3_small_full_load']:.2f}$^{{c}}$ & {c['fargate_2vcpu_4gb']:.2f}$^{{b}}$ \\\\",
              r"Storage & equal, excluded & 20 GB included \\", r"Data transfer out & equal, excluded & equal, excluded \\",
              r"Managed services & none & in compute \\", r"\midrule",
              f"Total, light load & {c['vm_t3_small_low_util']:.2f} & {fr['usd_month']:.2f} \\\\",
              f"Total, 2 vCPUs busy & {c['vm_t3_small_full_load']:.2f} & {c['fargate_2vcpu_4gb']:.2f} \\\\",
              r"\bottomrule", r"\end{tabular}",
              r"\\[2pt]\parbox{0.95\columnwidth}{\scriptsize t3.small: 2 vCPUs, 2~GiB, burstable. $^{a}$" + f"{fr['vcpu']:g}" + r" vCPU, " + f"{fr['gb']:g}" +
              r"~GB task, enough for the measured footprint. $^{b}$2 vCPUs, 4~GB (smallest memory for 2 vCPUs). $^{c}$Including surplus credits of 0.05~USD per vCPU-hour above the 20\,\% baseline. Prices from the AWS Price List API, accessed 27~Nov.~2026.}",
              r"\end{table}"]
        (TAB / "cost.tex").write_text("\n".join(cl) + "\n")
    img = load("image_size.csv")
    if not img.empty:
        def ib(target, measure, art_sub):
            r = img[(img.target == target) & (img.measure == measure) & (img.artifact.str.contains(art_sub, regex=False))]
            return float(r["bytes"].iloc[0]) / 1e6 if len(r) else float("nan")
        rt = ib("all", "file_bytes", "runtime")
        il = [r"\begin{table}[t]", r"\caption{Image and Disk Footprint (MB)}", r"\label{tab:image}", r"\centering", r"\footnotesize",
              r"\begin{tabular}{@{}lrrr@{}}", r"\toprule", r"Measure & VM & LXC & Docker \\", r"\midrule",
              f"Base image download (compressed) & {ib('vm', 'file_bytes', 'cloud image'):.0f} & {ib('lxc', 'file_bytes', 'template'):.0f} & {ib('docker', 'docker_inspect_size', 'sen421-api'):.0f}$^{{\\ast}}$ \\\\",
              f"Shared runtime archive & {rt:.0f} & {rt:.0f} & incl. \\\\",
              f"Unpacked on disk (golden image) & {ib('vm', 'lv_used_bytes', 'golden'):.0f} & {ib('lxc', 'lv_used_bytes', 'golden'):.0f} & {ib('docker', 'docker_export_bytes', 'rootfs'):.0f} \\\\",
              f"Deployed disk size (LV) & {ib('vm', 'lv_size_bytes', 'VM 9001'):.0f} & {ib('lxc', 'lv_size_bytes', 'LXC 9101'):.0f} & -- \\\\",
              r"\bottomrule", r"\end{tabular}",
              r"\\[2pt]\parbox{0.95\columnwidth}{\scriptsize $^{\ast}$Compressed image content including the runtime; the Docker host container itself adds a "
              + f"{ib('docker', 'lv_used_bytes', 'Docker host'):.0f}" + r"~MB root file system with the Docker engine.}",
              r"\end{table}"]
        (TAB / "image.tex").write_text("\n".join(il) + "\n")
    print(json.dumps(summary, indent=1, default=lambda o: round(float(o), 4))[:3000])


if __name__ == "__main__":
    main()
