#!/usr/bin/env python3
"""Render captured console output (results/evidence/*.txt) as terminal-style PNG screenshots for the report."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "results" / "evidence"
FIG = ROOT / "results" / "figures"
FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 22)
BOLD = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 22)


def render(files, title, out, width_chars=104):
    lines = []
    for f in files:
        lines += (EV / f).read_text().rstrip("\n").splitlines() + [""]
    lines = lines[:-1]
    cw, lh = FONT.getbbox("M")[2], 28
    w, h = cw * width_chars + 40, lh * len(lines) + 70
    img = Image.new("RGB", (w, h), "#1e1f22")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 40], fill="#2b2d31")
    for i, col in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
        d.ellipse([16 + i * 26, 12, 32 + i * 26, 28], fill=col)
    d.text((110, 8), title, font=FONT, fill="#c8c8c8")
    y = 54
    for ln in lines:
        ln = ln if len(ln) <= width_chars else ln[: width_chars - 1] + "…"
        is_prompt = "$ " in ln[:60] or ln.startswith("root@pve")
        d.text((20, y), ln, font=BOLD if is_prompt else FONT, fill="#7ee787" if is_prompt else "#e6e6e6")
        y += lh
    img.save(out, dpi=(300, 300))
    print(out, img.size)


render(["proxmox-guests.txt", "docker.txt"], "ssh root@pve  /  ssh bench@sen421-docker", FIG / "console_guests.png")
render(["k6-run.txt", "systemd-analyze-vm.txt"], "dogukan@dogukan-ubuntu  /  ssh bench@sen421-vm", FIG / "console_k6_boot.png")
