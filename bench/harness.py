#!/usr/bin/env python3
"""SEN421 Topic 2 measurement harness: runs on the desktop and controls Proxmox over SSH.

Targets: KVM VM 9001, LXC system container 9101, Docker container inside LXC 9201.
Resume-safe: every finished run is appended to its CSV immediately; run_ids already recorded as ok are skipped.
"""
import argparse
import csv
import http.client
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "results" / "raw"
SSH_DIR = Path.home() / ".ssh" / "s421cm"   # short path: unix sockets are limited to ~108 chars
HOME = Path.home()
PVE = "root@192.168.1.146"
PVE_KEY = str(HOME / ".ssh/dogukan_main")
GUEST_KEY = str(HOME / ".ssh/sen421_bench")
LOADGEN_CPUS = "8-15,24-31"        # desktop CCD1; the harness itself runs on 8-15
WORK_N = int(os.environ.get("SEN421_WORK_N", "20000"))
IDLE_WAIT_S = 30
GW = "192.168.1.1"

TARGETS = {
    "vm": {"kind": "vm", "id": 9001, "ip": "192.168.1.201", "cgroup": "/sys/fs/cgroup/qemu.slice/9001.scope"},
    "lxc": {"kind": "lxc", "id": 9101, "ip": "192.168.1.202", "cgroup": "/sys/fs/cgroup/lxc/9101"},
    "docker": {"kind": "docker", "id": 9201, "ip": "192.168.1.203", "ct_cgroup": "/sys/fs/cgroup/lxc/9201"},
}
PROV = {
    "vm": {"tpl": 9000, "id": 9011, "ip": "192.168.1.211", "mac": "BC:24:11:53:00:11"},
    "lxc": {"tpl": 9100, "id": 9111, "ip": "192.168.1.212", "mac": "BC:24:11:53:01:11"},
}
DOCKER_OPTS = "--runtime=runc --network host --memory 2g --memory-swap 2g sen421-api:1.0"
ORDER = ["vm", "lxc", "docker"]


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def rotate(items, rep):
    k = (rep - 1) % len(items)
    return items[k:] + items[:k]


# ---------------------------------------------------------------- ssh helpers
def pve_cmd():
    SSH_DIR.mkdir(parents=True, exist_ok=True)
    return ["ssh", "-i", PVE_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ControlMaster=auto",
            "-o", f"ControlPath={SSH_DIR}/pve-%C", "-o", "ControlPersist=20m", PVE]


def guest_cmd(ip):
    SSH_DIR.mkdir(parents=True, exist_ok=True)
    return ["ssh", "-i", GUEST_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ControlMaster=auto",
            "-o", f"ControlPath={SSH_DIR}/g-%C", "-o", "ControlPersist=20m", "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", f"bench@{ip}"]


def run(argv, check=True, timeout=900):
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"rc={r.returncode}: {' '.join(argv[-1:])[:160]} :: {r.stderr.strip()[-300:]}")
    return r.stdout


def pve(cmd, **kw):
    return run(pve_cmd() + [cmd], **kw)


def guest(ip, cmd, **kw):
    return run(guest_cmd(ip) + [cmd], **kw)


def drop_guest_master(ip):
    subprocess.run(guest_cmd(ip)[:-1] + ["-O", "exit", f"bench@{ip}"], capture_output=True, timeout=10)


def wait_guest_ssh(ip, timeout=300):
    drop_guest_master(ip)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if subprocess.run(guest_cmd(ip) + ["true"], capture_output=True, timeout=15).returncode == 0:
            return
        drop_guest_master(ip)
        time.sleep(1)
    raise TimeoutError(f"ssh {ip}")


def ctrl_overhead_ms(via, ip):
    argv = pve_cmd() + ["true"] if via == "pve" else guest_cmd(ip) + ["true"]
    vals = []
    for _ in range(3):
        t = time.perf_counter_ns()
        subprocess.run(argv, capture_output=True, timeout=30)
        vals.append((time.perf_counter_ns() - t) / 1e6)
    return statistics.median(vals)


def flush_arp(ip):
    subprocess.run(["sudo", "ip", "neigh", "flush", "to", ip], capture_output=True)


# ---------------------------------------------------------------- http helpers
def http_ok(ip, path="/health", timeout=1.0):
    try:
        c = http.client.HTTPConnection(ip, 8080, timeout=timeout)
        c.request("GET", path)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status == 200
    except Exception:
        return False


def wait_ready(ip, timeout=600, interval=0.01):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if http_ok(ip):
            return time.time_ns()
        time.sleep(interval)
    raise TimeoutError(f"not ready: {ip}")


def wait_down(ip, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not http_ok(ip, timeout=0.5):
            return
        time.sleep(0.05)
    raise TimeoutError(f"still up: {ip}")


# ---------------------------------------------------------------- csv helpers (resume-safe)
def done_ids(path):
    if not path.exists():
        return set()
    with path.open(newline="") as f:
        return {r["run_id"] for r in csv.DictReader(f) if r.get("status") == "ok"}


def append_row(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- target state
def status(kind, gid):
    out = pve(f"{'qm' if kind == 'vm' else 'pct'} status {gid}", check=False)
    return out.split()[-1] if out.strip() else "missing"


def stop_guest(kind, gid):
    if status(kind, gid) == "running":
        if kind == "vm":
            pve(f"qm shutdown {gid} --timeout 180")
        else:
            pve(f"pct shutdown {gid} --timeout 90")


def docker_host_up():
    t = TARGETS["docker"]
    if status("lxc", t["id"]) != "running":
        pve(f"pct start {t['id']}")
    wait_guest_ssh(t["ip"], 180)
    for _ in range(120):
        if subprocess.run(guest_cmd(t["ip"]) + ["docker info >/dev/null 2>&1"], capture_output=True).returncode == 0:
            return
        time.sleep(1)
    raise TimeoutError("docker daemon")


def only(name):
    """Stop every other target, so exactly one target uses CPUs 6,7."""
    for other in ORDER:
        if other == name:
            continue
        t = TARGETS[other]
        stop_guest("vm" if t["kind"] == "vm" else "lxc", t["id"])
    for p in PROV.values():
        cleanup_prov(p, quiet=True)


def ensure_running(name):
    only(name)
    t = TARGETS[name]
    if t["kind"] == "docker":
        docker_host_up()
        if not http_ok(t["ip"]):
            guest(t["ip"], "docker rm -f api api-s0 >/dev/null 2>&1; " + f"docker run -d --name api {DOCKER_OPTS} >/dev/null")
    elif status(t["kind"], t["id"]) != "running":
        pve(f"{'qm' if t['kind'] == 'vm' else 'pct'} start {t['id']}")
    wait_ready(t["ip"], 600)
    if t["kind"] != "docker":
        wait_guest_ssh(t["ip"], 300)


def docker_cgroup(container="api"):
    t = TARGETS["docker"]
    cid = guest(t["ip"], f"docker inspect -f '{{{{.Id}}}}' {container}").strip()
    return f"{t['ct_cgroup']}/ns/system.slice/docker-{cid}.scope"


def target_cgroup(name):
    return docker_cgroup() if name == "docker" else TARGETS[name]["cgroup"]


# ---------------------------------------------------------------- memory sampling
def parse_kv(text):
    out = {}
    for line in text.splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2:
            try:
                out[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return out


def memory_snapshot(name):
    t = TARGETS[name]
    cg = target_cgroup(name)
    script = (f"echo current $(cat {cg}/memory.current); echo peak $(cat {cg}/memory.peak 2>/dev/null || echo -1); "
              f"grep -E '^(anon|file|kernel|shmem|sock|slab) ' {cg}/memory.stat")
    if name == "vm":
        script += ("; p=$(cat /run/qemu-server/9001.pid); grep -E '^(Rss|Pss|Pss_Anon|Pss_File|AnonHugePages):' "
                   "/proc/$p/smaps_rollup | sed 's/^/qemu_/'; echo ksm_merging_pages $(cat /proc/$p/ksm_merging_pages)")
    if name == "docker":
        ct = t["ct_cgroup"]
        script += f"; echo ct_current $(cat {ct}/memory.current); grep -E '^(anon|file) ' {ct}/memory.stat | sed 's/^/ct_/'"
    kv = parse_kv(pve(script))
    row = {k: kv.get(k, "") for k in ["current", "peak", "anon", "file", "kernel", "shmem", "sock", "slab"]}
    row.update({"qemu_rss_kb": kv.get("qemu_Rss", ""), "qemu_pss_kb": kv.get("qemu_Pss", ""),
                "qemu_pss_anon_kb": kv.get("qemu_Pss_Anon", ""), "qemu_anonhuge_kb": kv.get("qemu_AnonHugePages", ""),
                "ksm_merging_pages": kv.get("ksm_merging_pages", ""), "ct_current": kv.get("ct_current", ""),
                "ct_anon": kv.get("ct_anon", ""), "ct_file": kv.get("ct_file", "")})
    if name == "docker":
        row["guest_view"] = guest(t["ip"], "docker stats --no-stream --format '{{.MemUsage}}' api", check=False).strip()
    else:
        row["guest_view"] = guest(t["ip"], "free -b | awk 'NR==2{print \"used=\"$3\" buffcache=\"$6}'", check=False).strip()
    return row


# ---------------------------------------------------------------- startup scenarios
def save_boot_info(name, tag):
    t = TARGETS[name]
    out = guest(t["ip"], "systemd-analyze time; echo ---; systemd-analyze critical-chain sen421-api.service; "
                         "echo ---; systemd-analyze blame | head -15", check=False)
    p = RAW / "boot" / f"{name}-{tag}.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(out)


def startup_row(run_id, name, scenario, rep, ms, ctrl, clone_ms="", status_="ok", notes=""):
    return {"run_id": run_id, "target": name, "scenario": scenario, "rep": rep, "t_ready_ms": f"{ms:.1f}" if ms != "" else "",
            "clone_ms": clone_ms, "ctrl_overhead_ms": f"{ctrl:.1f}", "started_at": now_iso(), "status": status_, "notes": notes}


def measure_start(name, scenario, rep, idle_mem=False):
    """S1 (warm) or S2 (cold page cache): from stopped to first HTTP 200."""
    t = TARGETS[name]
    ip = t["ip"]
    if t["kind"] == "docker":
        only("docker")
        docker_host_up()
        guest(ip, "docker rm -f api api-s0 >/dev/null 2>&1 || true")
        wait_down(ip)
        via, cmd = "guest", f"docker run -d --name api {DOCKER_OPTS}"
    else:
        only(name)
        stop_guest(t["kind"], t["id"])
        via, cmd = "pve", f"{'qm' if t['kind'] == 'vm' else 'pct'} start {t['id']}"
    if scenario == "S2":
        pve("sync; echo 3 > /proc/sys/vm/drop_caches")
    flush_arp(ip)
    ctrl = ctrl_overhead_ms(via, ip)
    argv = (pve_cmd() if via == "pve" else guest_cmd(ip)) + [cmd]
    t0 = time.time_ns()
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    t1 = wait_ready(ip, 600)
    proc.wait(timeout=300)
    ms = (t1 - t0) / 1e6
    if t["kind"] != "docker":
        wait_guest_ssh(ip, 300)
        save_boot_info(name, f"{scenario}-r{rep}")
    if idle_mem:
        time.sleep(IDLE_WAIT_S)
        row = {"run_id": f"{name}-idle-r{rep}", "target": name, "rep": rep, "sampled_at": now_iso(), "status": "ok"}
        row.update(memory_snapshot(name))
        append_row(RAW / "memory_idle.csv", row)
    return ms, ctrl


def measure_app_start(name, rep):
    """S0: the OS/container host is already running; stop the app, then time its start to first HTTP 200."""
    t = TARGETS[name]
    ip = t["ip"]
    if t["kind"] == "docker":
        docker_host_up()
        guest(ip, "docker rm -f api >/dev/null 2>&1; docker inspect api-s0 >/dev/null 2>&1 || "
                  f"docker create --name api-s0 {DOCKER_OPTS} >/dev/null; docker stop -t 5 api-s0 >/dev/null 2>&1 || true")
        wait_down(ip)
        cmd = "docker start api-s0"
    else:
        ensure_running(name)
        guest(ip, "sudo systemctl stop sen421-api")
        wait_down(ip)
        cmd = "sudo systemctl start sen421-api"
    ctrl = ctrl_overhead_ms("guest", ip)
    t0 = time.time_ns()
    proc = subprocess.Popen(guest_cmd(ip) + [cmd], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    t1 = wait_ready(ip, 120)
    proc.wait(timeout=120)
    if t["kind"] == "docker":
        guest(ip, "docker stop -t 5 api-s0 >/dev/null")
    return (t1 - t0) / 1e6, ctrl


def cleanup_prov(p, quiet=False):
    kind = "vm" if p["id"] < 9100 else "lxc"
    if status(kind, p["id"]) == "missing":
        return
    if kind == "vm":
        pve(f"qm stop {p['id']} --skiplock 1 >/dev/null 2>&1; qm destroy {p['id']} --purge 1", check=not quiet)
    else:
        pve(f"pct stop {p['id']} >/dev/null 2>&1; pct destroy {p['id']} --purge 1", check=not quiet)


def measure_provision(name, rep):
    """S3: new instance from the golden image (linked clone), configured and started, until first HTTP 200."""
    p = PROV[name]
    only(None)
    stop_guest("vm" if name == "vm" else "lxc", TARGETS[name]["id"])
    cleanup_prov(p, quiet=True)
    flush_arp(p["ip"])
    ctrl = ctrl_overhead_ms("pve", p["ip"])
    t0 = time.time_ns()
    if name == "vm":
        pve(f"qm clone {p['tpl']} {p['id']} --name sen421-prov-vm --pool sen421")
        tc = time.time_ns()
        pve(f"qm set {p['id']} --net0 virtio={p['mac']},bridge=vmbr0,firewall=0 --ipconfig0 ip={p['ip']}/24,gw={GW}")
        start = f"qm start {p['id']}"
    else:
        pve(f"pct clone {p['tpl']} {p['id']} --hostname sen421-prov-lxc --pool sen421")
        tc = time.time_ns()
        pve(f"grep -q '^lxc.cgroup2.cpuset.cpus' /etc/pve/lxc/{p['id']}.conf || echo 'lxc.cgroup2.cpuset.cpus: 6,7' >> /etc/pve/lxc/{p['id']}.conf; "
            f"pct set {p['id']} --net0 name=eth0,bridge=vmbr0,ip={p['ip']}/24,gw={GW},hwaddr={p['mac']},firewall=0")
        start = f"pct start {p['id']}"
    proc = subprocess.Popen(pve_cmd() + [start], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    t1 = wait_ready(p["ip"], 900)
    proc.wait(timeout=300)
    cleanup_prov(p)
    return (t1 - t0) / 1e6, (tc - t0) / 1e6, ctrl


def phase_startup(reps_s1=5, reps_s2=3, reps_s3=3):
    path = RAW / "startup.csv"
    done = done_ids(path)

    def attempt(run_id, fn, name, scenario, rep):
        if run_id in done:
            return
        for k in range(3):
            try:
                res = fn()
                if scenario == "S3":
                    ms, clone_ms, ctrl = res
                    append_row(path, startup_row(run_id, name, scenario, rep, ms, ctrl, f"{clone_ms:.1f}"))
                else:
                    ms, ctrl = res
                    append_row(path, startup_row(run_id, name, scenario, rep, ms, ctrl))
                log(f"{run_id}: {ms:.0f} ms")
                return
            except Exception as e:   # noqa: BLE001 - record and retry
                log(f"{run_id}: attempt {k + 1} failed: {e}")
                if k == 2:
                    append_row(path, startup_row(run_id, name, scenario, rep, "", 0.0, status_="failed", notes=str(e)[:200]))

    for rep in range(1, reps_s1 + 1):
        for name in rotate(ORDER, rep):
            attempt(f"{name}-S1-r{rep}", lambda n=name, r=rep: measure_start(n, "S1", r, idle_mem=True), name, "S1", rep)
            attempt(f"{name}-S0-r{rep}", lambda n=name, r=rep: measure_app_start(n, r), name, "S0", rep)
    for rep in range(1, reps_s2 + 1):
        for name in rotate(ORDER, rep):
            attempt(f"{name}-S2-r{rep}", lambda n=name, r=rep: measure_start(n, "S2", r), name, "S2", rep)
    for rep in range(1, reps_s3 + 1):
        for name in rotate(["vm", "lxc"], rep):
            attempt(f"{name}-S3-r{rep}", lambda n=name, r=rep: measure_provision(n, r), name, "S3", rep)


# ---------------------------------------------------------------- throughput (closed model)
def counters(name):
    cg = target_cgroup(name)
    extra = f"; echo ct_usage $(awk '/^usage_usec/{{print $2}}' {TARGETS['docker']['ct_cgroup']}/cpu.stat)" if name == "docker" else ""
    out = pve(f"echo t $(date +%s%N); echo usage $(awk '/^usage_usec/{{print $2}}' {cg}/cpu.stat); "
              "head -1 /proc/stat; echo vm101 $(awk '/^usage_usec/{print $2}' /sys/fs/cgroup/qemu.slice/101.scope/cpu.stat); "
              "echo vm102 $(awk '/^usage_usec/{print $2}' /sys/fs/cgroup/qemu.slice/102.scope/cpu.stat); "
              "echo load $(cut -d' ' -f1 /proc/loadavg); echo memavail $(awk '/MemAvailable/{print $2}' /proc/meminfo)" + extra)
    c = {}
    for line in out.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "cpu":
            vals = list(map(int, parts[1:]))
            c["host_total"] = sum(vals[:8])   # user..steal; guest and guest_nice are already included in user/nice
            c["host_idle"] = vals[3] + vals[4]
        elif len(parts) >= 2:
            try:
                c[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return c


def run_k6(ip, endpoint, vus, duration, out):
    argv = ["taskset", "-c", LOADGEN_CPUS, "k6", "run", "--quiet", "--no-color",
            "-e", f"TARGET=http://{ip}:8080", "-e", f"ENDPOINT={endpoint}", "-e", f"VUS={vus}",
            "-e", f"DURATION={duration}", "-e", f"OUT={out}", str(ROOT / "bench/k6/closed.js")]
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    _, st, ru = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(st)
    return proc.returncode, ru.ru_utime + ru.ru_stime


def rps_session(name, rep, configs, path, done, duration="30s"):
    t = TARGETS[name]
    todo = [c for c in configs if f"{name}-{c[0].strip('/').split('?')[0]}-{c[1]}-r{rep}" not in done]
    if not todo:
        return
    ensure_running(name)
    log(f"{name} r{rep}: warm-up")
    run_k6(t["ip"], "/health", 64, "10s", str(ROOT / ".work/warmup.json"))
    for endpoint, vus in todo:
        ep_name = endpoint.strip("/").split("?")[0]
        run_id = f"{name}-{ep_name}-{vus}-r{rep}"
        cg = target_cgroup(name)
        series = RAW / "memory_load" / f"{run_id}.csv"
        series.parent.mkdir(parents=True, exist_ok=True)
        sampler_cmd = (f"timeout 60 sh -c 'while :; do echo $(date +%s.%N) $(cat {cg}/memory.current) "
                       f"$(awk \"/^anon /{{a=\\$2}} /^file /{{f=\\$2}} END{{print a, f}}\" {cg}/memory.stat); sleep 1; done'")
        before = counters(name)
        with series.open("w") as fh:
            fh.write("t memory_current anon file\n")
            fh.flush()
            sampler = subprocess.Popen(pve_cmd() + [sampler_cmd], stdout=fh, stderr=subprocess.DEVNULL)
            out_json = RAW / "k6" / f"{run_id}.json"
            out_json.parent.mkdir(parents=True, exist_ok=True)
            rc, k6_cpu = run_k6(t["ip"], endpoint, vus, duration, str(out_json))
            after = counters(name)
            sampler.terminate()
            sampler.wait(timeout=10)
        mem = []
        for line in series.read_text().splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                mem.append(int(parts[1]))
        s = json.loads(out_json.read_text())
        m = s["metrics"]
        d = m["http_req_duration"]["values"]
        reqs = m["http_reqs"]["values"]["count"]
        wall = (after["t"] - before["t"]) / 1e9
        cpu_s = (after["usage"] - before["usage"]) / 1e6
        host_busy = 1 - (after["host_idle"] - before["host_idle"]) / max(1, after["host_total"] - before["host_total"])
        row = {"run_id": run_id, "target": name, "endpoint": ep_name, "vus": vus, "rep": rep, "work_n": WORK_N,
               "k6_rc": rc, "duration_s": round(s["state"]["testRunDurationMs"] / 1000, 3), "reqs": reqs,
               "rps": round(m["http_reqs"]["values"]["rate"], 2),
               "lat_avg_ms": round(d["avg"], 3), "lat_min_ms": round(d["min"], 3), "lat_med_ms": round(d["med"], 3),
               "lat_p90_ms": round(d["p(90)"], 3), "lat_p95_ms": round(d["p(95)"], 3), "lat_p99_ms": round(d["p(99)"], 3),
               "lat_max_ms": round(d["max"], 3), "err_rate": round(m["http_req_failed"]["values"]["rate"], 6),
               "target_cpu_s": round(cpu_s, 3), "cpu_ms_per_req": round(1000 * cpu_s / max(1, reqs), 4),
               "ct_cpu_s": round((after.get("ct_usage", 0) - before.get("ct_usage", 0)) / 1e6, 3) if name == "docker" else "",
               "host_cpu_util": round(host_busy, 4), "k6_cpu_s": round(k6_cpu, 2), "wall_s": round(wall, 2),
               "mem_max": max(mem) if mem else "", "mem_mean": int(statistics.mean(mem)) if mem else "",
               "vm101_cpu_s": round((after.get("vm101", 0) - before.get("vm101", 0)) / 1e6, 3),
               "vm102_cpu_s": round((after.get("vm102", 0) - before.get("vm102", 0)) / 1e6, 3),
               "load1": after.get("load", ""), "memavail_kb": after.get("memavail", ""),
               "started_at": now_iso(), "status": "ok" if rc == 0 else "failed"}
        append_row(path, row)
        log(f"{run_id}: {row['rps']} req/s, p95 {row['lat_p95_ms']} ms, err {row['err_rate']}")
        time.sleep(2)


def phase_rps(reps=3, vus_levels=(16, 64, 256), duration="30s"):
    path = RAW / "rps_closed.csv"
    done = done_ids(path)
    base = [(ep, v) for ep in ("/health", f"/work?n={WORK_N}") for v in vus_levels]
    for rep in range(1, reps + 1):
        for name in rotate(ORDER, rep):
            configs = rotate(base, rep)
            for k in range(3):
                try:
                    rps_session(name, rep, configs, path, done, duration)
                    break
                except Exception as e:   # noqa: BLE001
                    log(f"rps {name} r{rep}: attempt {k + 1} failed: {e}")
                    done = done_ids(path)
    for name in ORDER:
        t = TARGETS[name]
        stop_guest("vm" if t["kind"] == "vm" else "lxc", t["id"])


# ---------------------------------------------------------------- image size, energy, env
def phase_image():
    rows = []

    def add(target, artifact, measure, nbytes, method):
        rows.append({"target": target, "artifact": artifact, "measure": measure, "bytes": int(nbytes), "method": method})

    w = "/root/sen421-work"
    for f, target, art in [("ubuntu-26.04-server-cloudimg-amd64.img", "vm", "Ubuntu 26.04 cloud image (qcow2, compressed)"),
                           ("sen421-runtime.tar.gz", "all", "runtime bundle /opt/sen421-api (tar.gz)"),
                           ("sen421-api_1.0.docker.tar.gz", "docker", "docker save | gzip")]:
        add(target, art, "file_bytes", pve(f"stat -c %s {w}/{f}").strip(), f"stat -c %s {w}/{f}")
    add("lxc", "ubuntu-26.04-standard template (.tar.zst)", "file_bytes",
        pve("stat -c %s /var/lib/vz/template/cache/ubuntu-26.04-standard_26.04-1_amd64.tar.zst").strip(), "stat -c %s")
    vsize = json.loads(pve(f"qemu-img info --output=json {w}/ubuntu-26.04-server-cloudimg-amd64.img"))["virtual-size"]
    add("vm", "Ubuntu 26.04 cloud image", "virtual_size", vsize, "qemu-img info")
    for lv, target, art in [("base-9000-disk-0", "vm", "golden image disk (template 9000)"),
                            ("vm-9001-disk-0", "vm", "VM 9001 linked-clone delta"),
                            ("base-9100-disk-0", "lxc", "golden rootfs (template 9100)"),
                            ("vm-9101-disk-0", "lxc", "LXC 9101 linked-clone delta"),
                            ("vm-9201-disk-0", "docker", "Docker host CT 9201 rootfs")]:
        out = pve(f"lvs --noheadings --units b --nosuffix -o lv_size,data_percent pve/{lv}").split()
        add(target, art, "lv_used_bytes", float(out[0]) * float(out[1]) / 100, "lvs lv_size*data_percent")
        add(target, art, "lv_size_bytes", float(out[0]), "lvs lv_size")
    docker_host_up()
    ip = TARGETS["docker"]["ip"]
    add("docker", "sen421-api:1.0", "docker_inspect_size", guest(ip, "docker image inspect -f '{{.Size}}' sen421-api:1.0").strip(),
        "docker image inspect .Size")
    add("docker", "sen421-api:1.0", "docker_save_bytes", guest(ip, "docker save sen421-api:1.0 | wc -c").strip(), "docker save | wc -c")
    add("docker", "sen421-api:1.0 rootfs", "docker_export_bytes",
        guest(ip, "c=$(docker create sen421-api:1.0); docker export $c | wc -c; docker rm $c >/dev/null").strip(), "docker export | wc -c")
    path = RAW / "image_size.csv"
    if path.exists():
        path.unlink()
    for r in rows:
        append_row(path, r)
    (RAW / "image_size_docker_ls.txt").write_text(guest(ip, "docker image ls; docker system df -v", check=False))
    log(f"image sizes: {len(rows)} rows")


def phase_energy(tag):
    pv = pve("cat /sys/class/powercap/intel-rapl:0/energy_uj /sys/class/powercap/intel-rapl:0/max_energy_range_uj").split()
    dk = run(["sudo", "cat", "/sys/class/powercap/intel-rapl:0/energy_uj", "/sys/class/powercap/intel-rapl:0/max_energy_range_uj"]).split()
    ts = time.time_ns()
    for host, vals in (("pve", pv), ("desktop", dk)):
        append_row(RAW / "energy.csv", {"tag": tag, "host": host, "t_ns": ts, "energy_uj": vals[0], "max_range_uj": vals[1]})
    log(f"energy {tag} recorded")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["startup", "rps", "image", "energy-start", "energy-end", "all", "calibrate"])
    ap.add_argument("--rps-reps", type=int, default=3)
    a = ap.parse_args()
    try:
        os.sched_setaffinity(0, set(range(8, 16)))
    except OSError:
        pass
    if a.phase == "calibrate":
        ensure_running("vm")
        ip = TARGETS["vm"]["ip"]
        for n in (10000, 20000, 30000, 40000):
            vals = []
            for _ in range(15):
                t = time.perf_counter_ns()
                http_ok(ip, f"/work?n={n}", timeout=5)
                vals.append((time.perf_counter_ns() - t) / 1e6)
            log(f"n={n}: median {statistics.median(vals):.2f} ms")
        return
    if a.phase in ("image", "all"):
        phase_image()
    if a.phase in ("energy-start", "all"):
        phase_energy("start")
    if a.phase in ("startup", "all"):
        phase_startup()
    if a.phase in ("rps", "all"):
        phase_rps(reps=a.rps_reps)
    if a.phase in ("energy-end", "all"):
        phase_energy("end")
    log("phase finished: " + a.phase)


if __name__ == "__main__":
    sys.exit(main())
