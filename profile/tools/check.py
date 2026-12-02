#!/usr/bin/env python3
"""Headless-browser QA: python profile/tools/check.py [card-prefix ...] [--t SECONDS]
Reports overlapping / out-of-bounds <text> and writes screenshots to /tmp/shots (reduced-motion final frame + a frame at --t)."""
import sys, re, json
from pathlib import Path
from playwright.sync_api import sync_playwright

CARDS = Path(__file__).resolve().parents[1] / "cards"
SHOTS = Path("/tmp/shots"); SHOTS.mkdir(exist_ok=True)
args = [a for a in sys.argv[1:] if not a.startswith("--")]
t = 6.0
if "--t" in sys.argv:
    t = float(sys.argv[sys.argv.index("--t") + 1]); args = [a for a in args if a != str(t) and a != sys.argv[sys.argv.index("--t") + 1]]
files = sorted(p for p in CARDS.glob("*.svg") if not args or any(p.name.startswith(a) for a in args))

JS = """() => {
  const svg = document.querySelector('svg'); const vb = svg.viewBox.baseVal;
  const eff = el => { let o = 1; for (let n = el; n && n !== svg.parentNode; n = n.parentNode) { const a = n.getAttribute && n.getAttribute('opacity'); if (a !== null && a !== undefined) o *= parseFloat(a); } return o; };
  const out = []; const R = svg.getBoundingClientRect();
  const sx = vb.width / R.width, sy = vb.height / R.height;
  document.querySelectorAll('text').forEach(tx => {
    if (!tx.textContent.trim()) return; if (eff(tx) < 0.2) return;
    const r = tx.getBoundingClientRect(); if (r.width === 0) return;
    out.push({t: tx.textContent.trim().slice(0, 40), x: (r.left - R.left) * sx, y: (r.top - R.top) * sy, w: r.width * sx, h: r.height * sy});
  });
  return {texts: out, W: vb.width, H: vb.height};
}"""

def overlaps(a, b):
    ix = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    iy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    return ix > 2 and iy > 4 and ix * iy > 12

with sync_playwright() as p:
    br = p.chromium.launch()
    for f in files:
        svg = f.read_text(encoding="utf-8")
        for mode in ("reduce", "anim"):
            ctx = br.new_context(viewport={"width": 1320, "height": 1000}, reduced_motion="reduce" if mode == "reduce" else "no-preference")
            pg = ctx.new_page()
            pg.set_content(f"<html><body style='margin:20px;background:#0b0c0e'>{re.sub(r'^<\\?xml.*?\\?>', '', svg)}</body></html>")
            pg.wait_for_timeout(300)
            if mode == "anim":
                pg.evaluate("(t)=>{document.getAnimations().forEach(a=>{a.pause();a.currentTime=t*1000});const s=document.querySelector('svg');s.pauseAnimations();s.setCurrentTime(t)}", t)
                pg.wait_for_timeout(150)
            info = pg.evaluate(JS)
            if mode == "reduce":
                tx = info["texts"]; bad = []
                for i in range(len(tx)):
                    a = tx[i]
                    if a["x"] < -1 or a["y"] < -1 or a["x"] + a["w"] > info["W"] + 1 or a["y"] + a["h"] > info["H"] + 1:
                        bad.append(f"OUT-OF-BOUNDS  {a['t']!r} ({a['x']:.0f},{a['y']:.0f},{a['w']:.0f}x{a['h']:.0f})")
                    for j in range(i + 1, len(tx)):
                        if overlaps(a, tx[j]):
                            bad.append(f"OVERLAP  {a['t']!r}  x  {tx[j]['t']!r}")
                print(f"{f.name:28s} {info['W']}x{info['H']}  texts={len(tx):3d}  " + ("OK" if not bad else f"{len(bad)} ISSUE(S)"))
                for b in bad[:12]: print("    ", b)
            el = pg.query_selector("svg")
            el.screenshot(path=str(SHOTS / f"{f.stem}-{'final' if mode == 'reduce' else 't%g' % t}.png"))
            ctx.close()
    br.close()
