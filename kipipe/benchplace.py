"""Placement benchmark: kipipe's placer against a human layout of the same board. No model, no KiCad.

For each board: read the human .kicad_pcb, keep its parts, nets and outline, throw away the placement, re-place
with placer.py on the same outline, and score both placements the same way.

What is fair to give the placer, and what is not
- Given: the outline size, mounting holes where the human put them (a kipipe spec states mounting holes), and
  which edge a connector sits on (a kipipe spec states `edge` for connectors).
- Not given: any other position or rotation.
- The placer is top-side only; parts the human put on the bottom are placed on top. Bottom-side boards are
  harder for it, and the report says how many parts that affects.

Scores
- placed: parts the placer managed to put on the board, of all parts.
- HPWL ratio: half-perimeter wirelength of kipipe's placement / the human's, over nets with two or more pads,
  ground nets excluded (they go to a plane or pour). Below 1 means shorter estimated wiring than the human.
  Short wiring is not the whole story: humans spread parts for heat, assembly, test access and signal reasons
  the metric cannot see.
- neighbours: for each part, how many of its 3 nearest neighbours in the human layout are among its 5 nearest in
  kipipe's. Unaffected by the layout being mirrored or rotated as a whole; 1.0 means the same local grouping.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

from . import placer, sexpr
from .routability import _child, _children, _f, _net_name, _rot

CONN = re.compile(r"^(J|P|CN|CON|USB|X)\d", re.I)


def _courtyard(fp) -> tuple | None:
    xs, ys = [], []
    for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
        for g in _children(fp, kind):
            layer = _child(g, "layer")
            if not layer or "CrtYd" not in str(layer[1]):
                continue
            for key in ("start", "end", "mid", "center"):
                p = _child(g, key)
                if p:
                    xs.append(_f(p[1]))
                    ys.append(_f(p[2]))
            pts = _child(g, "pts")
            if pts:
                for p in _children(pts, "xy"):
                    xs.append(_f(p[1]))
                    ys.append(_f(p[2]))
            if kind == "fp_circle":
                c, e = _child(g, "center"), _child(g, "end")
                if c and e:
                    r = math.hypot(_f(e[1]) - _f(c[1]), _f(e[2]) - _f(c[2]))
                    xs += [_f(c[1]) - r, _f(c[1]) + r]
                    ys += [_f(c[2]) - r, _f(c[2]) + r]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def read(path) -> dict:
    tree = sexpr.parse(Path(path).read_text())
    parts = []
    for fp in _children(tree, "footprint"):
        at = _child(fp, "at") or ["at", 0, 0]
        x, y, rot = _f(at[1]), _f(at[2]), _f(at[3]) if len(at) > 3 else 0.0
        ref = next((str(p[2]) for p in _children(fp, "property") if len(p) > 2 and p[1] == "Reference"), None) \
            or next((str(t[2]) for t in _children(fp, "fp_text") if len(t) > 2 and t[1] == "reference"), "?")
        layer = str((_child(fp, "layer") or ["layer", "F.Cu"])[1])
        pads = []
        for pad in _children(fp, "pad"):
            pat = _child(pad, "at") or ["at", 0, 0]
            size = _child(pad, "size") or ["size", 1, 1]
            # pad (at) angles in the file include the footprint's own rotation; offsets are in the footprint frame
            pads.append({"num": str(pad[1]), "dx": _f(pat[1]), "dy": _f(pat[2]), "w": _f(size[1]), "h": _f(size[2]),
                         "net": _net_name(_child(pad, "net"))})
        lib = str(fp[1]) if len(fp) > 1 and isinstance(fp[1], str) else ""
        cy = _courtyard(fp)
        if cy is None and pads:
            cy = (min(p["dx"] - p["w"] / 2 for p in pads) - 0.25, min(p["dy"] - p["h"] / 2 for p in pads) - 0.25,
                  max(p["dx"] + p["w"] / 2 for p in pads) + 0.25, max(p["dy"] + p["h"] / 2 for p in pads) + 0.25)
        if cy is None:
            continue
        parts.append({"ref": ref, "lib": lib, "x": x, "y": y, "rot": rot, "bottom": layer.startswith("B."),
                      "pads": pads, "court": cy})
    xs, ys = [], []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for g in _children(tree, kind):
            layer = _child(g, "layer")
            if layer and str(layer[1]) == "Edge.Cuts":
                for key in ("start", "end", "mid", "center"):
                    p = _child(g, key)
                    if p:
                        xs.append(_f(p[1]))
                        ys.append(_f(p[2]))
                pts = _child(g, "pts")
                if pts:
                    for p in _children(pts, "xy"):
                        xs.append(_f(p[1]))
                        ys.append(_f(p[2]))
    return {"parts": parts, "bbox": (min(xs), min(ys), max(xs), max(ys))}


def _geo(part, nets_ok) -> dict:
    """placer.Geo for the four rotations, relative to the footprint origin."""
    geo = {}
    x0, y0, x1, y1 = part["court"]
    corners = [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]
    for r in placer.ROTS:
        cs = [_rot(cx, cy, r) for cx, cy in corners]
        pads = [((p["net"] if p["net"] in nets_ok else None),) + _rot(p["dx"], p["dy"], r) for p in part["pads"]]
        pb = None
        if part["pads"]:
            pxs = [q[1] for q in pads]
            pys = [q[2] for q in pads]
            pb = (min(pxs), min(pys), max(pxs), max(pys))
        geo[r] = placer.Geo(min(c[0] for c in cs), min(c[1] for c in cs), max(c[0] for c in cs), max(c[1] for c in cs), pads, pb)
    return geo


def _pad_xy(part, x, y, rot):
    return [(p["net"],) + tuple(a + b for a, b in zip((x, y), _rot(p["dx"], p["dy"], rot))) for p in part["pads"]]


def hpwl(positions) -> float:
    """positions: [(net, x, y)]. Ground nets are left out (plane or pour)."""
    box: dict[str, list] = {}
    for net, x, y in positions:
        if not net or net.upper() in placer.GROUND_NAMES:
            continue
        b = box.setdefault(net, [x, y, x, y, 0])
        b[0], b[1], b[2], b[3], b[4] = min(b[0], x), min(b[1], y), max(b[2], x), max(b[3], y), b[4] + 1
    return sum((b[2] - b[0]) + (b[3] - b[1]) for b in box.values() if b[4] >= 2)


def neighbour_agreement(a: dict, b: dict, k: int = 3, wide: int = 5) -> float:
    """a, b: {ref: (x, y)} for the same parts."""
    refs = [r for r in a if r in b]
    if len(refs) <= wide:
        return 1.0

    def near(pos, ref, n):
        x, y = pos[ref]
        return set(sorted((r for r in refs if r != ref), key=lambda r: (pos[r][0] - x) ** 2 + (pos[r][1] - y) ** 2)[:n])
    return sum(len(near(a, r, k) & near(b, r, wide)) / k for r in refs) / len(refs)


def bench(path, iterations: int = 3000, seed: int = 1) -> dict:
    import random
    random.seed(seed)
    d = read(path)
    bx0, by0, bx1, by1 = d["bbox"]
    w, h = bx1 - bx0, by1 - by0
    counts: dict[str, int] = {}
    for p in d["parts"]:
        for q in p["pads"]:
            if q["net"]:
                counts[q["net"]] = counts.get(q["net"], 0) + 1
    nets_ok = {n for n, c in counts.items() if c >= 2}
    parts, human = [], {}
    for p in d["parts"]:
        hx, hy = p["x"] - bx0, p["y"] - by0
        human[p["ref"]] = (hx, hy)
        hole = "MountingHole" in p["lib"] or (re.match(r"^(H|MH)\d", p["ref"]) and not any(q["net"] in nets_ok for q in p["pads"]))
        edge = None
        if CONN.match(p["ref"]) and not hole:
            g = _geo(p, nets_ok)[int(round(p["rot"] / 90) * 90) % 360]
            gaps = {"left": hx + g.xmin, "right": w - (hx + g.xmax), "top": hy + g.ymin, "bottom": h - (hy + g.ymax)}
            side = min(gaps, key=gaps.get)
            edge = side if gaps[side] < 3.0 else None
        rot = int(round(p["rot"] / 90) * 90) % 360
        part = placer.Part(p["ref"], _geo(p, nets_ok), edge=edge, locked=bool(hole), fp=p["lib"])
        if hole:
            part.x, part.y, part.rot, part.placed = hx, hy, rot, True
        parts.append((p, part))
    t0 = time.time()
    err = None
    try:
        placer.run([q for _, q in parts], width=w, height=h, iterations=iterations, log=lambda *a: None)
    except RuntimeError as e:
        err = str(e)[:200]
    dt = time.time() - t0
    placed = [(p, q) for p, q in parts if q.placed]
    k_pos = {q.ref: (q.x, q.y) for _, q in placed}
    hum = hpwl([t for p, _ in parts for t in _pad_xy(p, human[p["ref"]][0], human[p["ref"]][1], p["rot"])])
    kp = hpwl([t for p, q in placed for t in _pad_xy(p, q.x, q.y, q.rot)])
    return {"board": Path(path).stem, "size_mm": [round(w, 1), round(h, 1)], "parts": len(parts),
            "placed": len(placed), "bottom_parts": sum(1 for p, _ in parts if p["bottom"]),
            "edge_hints": sum(1 for _, q in parts if q.edge), "fixed_holes": sum(1 for _, q in parts if q.locked),
            "hpwl_human_mm": round(hum), "hpwl_kipipe_mm": round(kp),
            "hpwl_ratio": round(kp / hum, 3) if hum and len(placed) == len(parts) else None,
            "neighbours": round(neighbour_agreement(human, k_pos), 3), "seconds": round(dt, 1),
            "relaxed": list(getattr(placer.run, "relaxed", []) or []), "error": err, "iterations": iterations}


def table(rows) -> str:
    out = [f"{'board':30} {'parts':>5} {'placed':>6} {'bottom':>6} {'HPWL human':>10} {'kipipe':>8} {'ratio':>6} {'nbrs':>5} {'s':>6}"]
    for r in rows:
        ratio = f"{r['hpwl_ratio']:.2f}" if r["hpwl_ratio"] is not None else "-"
        out.append(f"{r['board'][:30]:30} {r['parts']:5d} {r['placed']:6d} {r['bottom_parts']:6d} {r['hpwl_human_mm']:10d} "
                   f"{r['hpwl_kipipe_mm']:8d} {ratio:>6} {r['neighbours']:5.2f} {r['seconds']:6.1f}"
                   + (f"  ({r['error']})" if r.get("error") else ""))
    return "\n".join(out)


def save(rows, path):
    Path(path).write_text(json.dumps(rows, indent=1))
