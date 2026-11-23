#!/usr/bin/env python3
"""Follow-up experiment: how much of the VM's warm start is firmware/boot-loader configuration?

Variants of VM 9001 (only QEMU arguments change; reverted at the end):
  default        Proxmox defaults (SeaBIOS boot menu with splash, GRUB)
  menu_off       -boot menu=off (no boot-menu wait)
  direct_kernel  -boot menu=off plus direct kernel boot (-kernel/-initrd/-append), skipping GRUB
"""
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402

W = "/root/sen421-work"
APPEND = "root=LABEL=cloudimg-rootfs ro console=tty1 console=ttyS0"
VARIANTS = {
    "default": None,
    "menu_off": "-boot menu=off",
    "direct_kernel": f"-boot menu=off -kernel {W}/vmlinuz -initrd {W}/initrd.img -append '{APPEND}'",
}
OUT = h.RAW / "boot_variants.csv"


def set_variant(args):
    if args is None:
        h.pve("qm set 9001 --delete args >/dev/null 2>&1 || true")
    else:
        h.pve(f"qm set 9001 --args {shlex.quote(args)} >/dev/null")


def run_once(variant, rep):
    vm = h.TARGETS["vm"]
    h.only("vm")
    h.stop_guest("vm", 9001)
    set_variant(VARIANTS[variant])
    h.flush_arp(vm["ip"])
    ctrl = h.ctrl_overhead_ms("pve", vm["ip"])
    t0 = time.time_ns()
    proc = subprocess.Popen(h.pve_cmd() + ["qm start 9001"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    t_qm = None
    while True:
        if t_qm is None and proc.poll() is not None:
            t_qm = time.time_ns()
        if h.http_ok(vm["ip"]):
            t1 = time.time_ns()
            break
        if time.time_ns() - t0 > 600e9:
            raise TimeoutError("not ready")
        time.sleep(0.01)
    proc.wait(timeout=120)
    if t_qm is None:
        t_qm = time.time_ns()
    h.wait_guest_ssh(vm["ip"], 300)
    h.save_boot_info("vm", f"{variant}-r{rep}")
    return (t1 - t0) / 1e6, (t_qm - t0) / 1e6, ctrl


def main():
    done = h.done_ids(OUT)
    order = list(VARIANTS)
    try:
        for rep in (1, 2, 3):
            for variant in h.rotate(order, rep):
                run_id = f"vm-{variant}-r{rep}"
                if run_id in done:
                    continue
                ms, qm_ms, ctrl = run_once(variant, rep)
                h.append_row(OUT, {"run_id": run_id, "variant": variant, "rep": rep, "t_ready_ms": f"{ms:.1f}",
                                   "qm_start_return_ms": f"{qm_ms:.1f}", "ctrl_overhead_ms": f"{ctrl:.1f}",
                                   "started_at": h.now_iso(), "status": "ok"})
                h.log(f"{run_id}: ready {ms:.0f} ms (qm start returned after {qm_ms:.0f} ms)")
    finally:
        h.stop_guest("vm", 9001)
        set_variant(None)
        h.log("VM 9001 args reverted: " + h.pve("qm config 9001 | grep -c '^args' || true").strip() + " args lines left")


if __name__ == "__main__":
    main()
