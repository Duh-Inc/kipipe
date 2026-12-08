"""Will this placed board route? A deterministic estimate made before the router runs.

No model and no KiCad: it reads the placed .kicad_pcb with kipipe's own s-expression parser.

What it measures
- Pin density: routable pins (pads on a net with two or more pads) per cm^2 per signal layer, for the whole
  board and for the worst 10 x 10 mm window. Plane layers do not count as signal layers.
- Wiring demand vs capacity: the rectilinear minimum spanning tree of every net gives the shortest wiring the
  router could possibly use. Capacity is the board area times the signal layers divided by the routing pitch
  (track width + clearance). Utilisation = demand / capacity. Real routers need detours and leave gaps, so they
  fail well before 100%.
- Ratsnest crossings: how many straight pad-to-pad connections of different nets cross, per signal layer. A
  rough measure of how tangled the placement is.

What it decides
- Every threshold is a "this rule fired" statement about kipipe's router, not a law of physics. Until enough
  past runs exist, the utilisation threshold is an uncalibrated default and the report says so.
- `calibrate()` reads past jobs (their routability numbers and whether Freerouting finished) and sets the
  threshold to just below the lowest utilisation that has ever failed, so the warning becomes "boards this dense
  have failed before" instead of a borrowed number.
- The suggested fix is solved from the threshold: the board area (same aspect ratio) or the layer count that
  brings utilisation back under it.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from . import sexpr

# Uncalibrated default. Measured 2026-12-08 on five human-routed KiCad demo boards (ecc83-pp, pic_programmer,
# interf_u, kit-dev-coldfire-xilinx_5213, video): real track length was 0.75 to 1.06 times the rectilinear MST
# demand below, and real utilisation (track length / capacity at 0.45 mm pitch) was 2 to 12 %. The default sits at
# about twice the densest of those. It is a starting point; `calibrate()` replaces it with your own failures.
DEFAULT_UTIL = 0.25
WINDOW_MM = 10.0
MIN_SAMPLES = 4             # runs needed (with at least one failure) before the calibrated threshold is used


def _home() -> Path:
    return Path(os.environ.get("KIPIPE_HOME") or Path.home() / ".local/share/kipipe")


# ---------------------------------------------------------------- reading the board

def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _child(node, name):
    for x in node:
        if isinstance(x, list) and x and x[0] == name:
            return x
    return None


def _children(node, name):
    return [x for x in node if isinstance(x, list) and x and x[0] == name]


def _net_name(net):
    """KiCad <= 9 writes (net 3 "GND"); newer files may write (net "GND"). Take the last string either way."""
    if not net:
        return None
    names = [x for x in net[1:] if isinstance(x, sexpr.Q)]
    if names:
        return str(names[-1]) or None
    bare = [str(x) for x in net[1:] if isinstance(x, str) and not str(x).lstrip("-").isdigit()]
    return bare[-1] if bare else None        # KiCad 5 leaves simple names unquoted: (net 3 GND)


def _rot(dx, dy, deg):
    """KiCad rotates counter-clockwise on screen with y pointing down."""
    a = math.radians(deg)
    return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


def footprints(tree):
    """KiCad 6+ writes (footprint ...); KiCad 5 wrote (module ...)."""
    return _children(tree, "footprint") + _children(tree, "module")


def _edge_points(g, ox=0.0, oy=0.0, orot=0.0):
    """Points of one Edge.Cuts item, moved into board coordinates when it belongs to a footprint."""
    pts = []
    for key in ("start", "end", "mid", "center"):
        p = _child(g, key)
        if p:
            pts.append((_f(p[1]), _f(p[2])))
    c, e = _child(g, "center"), _child(g, "end")
    if g[0] in ("gr_circle", "fp_circle") and c and e:
        r = math.hypot(_f(e[1]) - _f(c[1]), _f(e[2]) - _f(c[2]))
        pts += [(_f(c[1]) - r, _f(c[2]) - r), (_f(c[1]) + r, _f(c[2]) + r)]
    xy = _child(g, "pts")
    poly = [(_f(p[1]), _f(p[2])) for p in _children(xy, "xy")] if xy else []
    pts += poly
    if ox or oy or orot:
        moved = []
        for x, y in pts:
            dx, dy = _rot(x, y, orot)
            moved.append((ox + dx, oy + dy))
        pts = moved
    return pts, (pts[-len(poly):] if poly else [])


def outline(tree):
    """(bbox, area) of the board outline: every Edge.Cuts item, including outlines drawn inside a footprint.
    The area is exact when one polygon is the outer outline; otherwise the bounding box (cutouts not subtracted)."""
    xs, ys, polys = [], [], []
    items = [(g, 0.0, 0.0, 0.0) for k in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly", "gr_curve") for g in _children(tree, k)]
    for fp in footprints(tree):
        at = _child(fp, "at") or ["at", 0, 0]
        o = (_f(at[1]), _f(at[2]), _f(at[3]) if len(at) > 3 else 0.0)
        items += [(g, *o) for k in ("fp_line", "fp_rect", "fp_arc", "fp_circle", "fp_poly", "fp_curve") for g in _children(fp, k)]
    for g, ox, oy, orot in items:
        layer = _child(g, "layer")
        if not layer or str(layer[1]) != "Edge.Cuts":
            continue
        pts, poly = _edge_points(g, ox, oy, orot)
        xs += [p[0] for p in pts]
        ys += [p[1] for p in pts]
        if len(poly) >= 3:
            polys.append(poly)
    if not xs:
        return None, 0.0
    bbox = (min(xs), min(ys), max(xs), max(ys))
    area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    for poly in polys:                                   # a polygon spanning the whole extent is the outer outline
        px, py = [p[0] for p in poly], [p[1] for p in poly]
        if abs(min(px) - bbox[0]) < 0.01 and abs(min(py) - bbox[1]) < 0.01 and abs(max(px) - bbox[2]) < 0.01 and abs(max(py) - bbox[3]) < 0.01:
            area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    return bbox, area


def read_board(path) -> dict:
    tree = sexpr.parse(Path(path).read_text())
    copper, planes = [], []
    lay = _child(tree, "layers")
    for entry in (lay[1:] if lay else []):
        if isinstance(entry, list) and len(entry) >= 3 and str(entry[1]).endswith(".Cu"):
            copper.append(str(entry[1]))
            if str(entry[2]) == "power":
                planes.append(str(entry[1]))
    pads = []
    for fp in footprints(tree):
        at = _child(fp, "at") or ["at", 0, 0]
        fx, fy, frot = _f(at[1]), _f(at[2]), _f(at[3]) if len(at) > 3 else 0.0
        ref = next((str(p[2]) for p in _children(fp, "property") if len(p) > 2 and p[1] == "Reference"), None)
        if ref is None:
            ref = next((str(t[2]) for t in _children(fp, "fp_text") if len(t) > 2 and t[1] == "reference"), "?")
        for pad in _children(fp, "pad"):
            pat = _child(pad, "at") or ["at", 0, 0]
            dx, dy = _rot(_f(pat[1]), _f(pat[2]), frot)
            pads.append({"ref": ref, "pad": str(pad[1]), "x": fx + dx, "y": fy + dy, "net": _net_name(_child(pad, "net"))})
    bbox, area = outline(tree)
    if bbox is None:                                     # no outline: fall back to the pads' extent
        xs, ys = [p["x"] for p in pads] or [0], [p["y"] for p in pads] or [0]
        bbox = (min(xs), min(ys), max(xs), max(ys))
        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    return {"copper": copper, "planes": planes, "pads": pads, "bbox": bbox, "area_mm2": area}


# ---------------------------------------------------------------- geometry

def _mst(points):
    """Prim's algorithm on rectilinear distance. Returns the list of edges (pairs of points)."""
    n = len(points)
    if n < 2:
        return []
    inside = [False] * n
    best = [math.inf] * n
    parent = [-1] * n
    best[0] = 0.0
    edges = []
    for _ in range(n):
        i = min((k for k in range(n) if not inside[k]), key=lambda k: best[k])
        inside[i] = True
        if parent[i] >= 0:
            edges.append((points[parent[i]], points[i]))
        xi, yi = points[i]
        for k in range(n):
            if not inside[k]:
                d = abs(points[k][0] - xi) + abs(points[k][1] - yi)
                if d < best[k]:
                    best[k], parent[k] = d, i
    return edges


def _cross(a, b, c, d) -> bool:
    """Proper intersection of segments ab and cd (shared endpoints do not count)."""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)
    if a in (c, d) or b in (c, d):
        return False
    return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0


def _crossings(segs) -> int:
    """segs: list of (net, p, q). Counts crossings between different nets, with a bounding-box prefilter."""
    boxes = [(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])) for _, p, q in segs]
    order = sorted(range(len(segs)), key=lambda i: boxes[i][0])
    n = 0
    for ii, i in enumerate(order):
        bi = boxes[i]
        for j in order[ii + 1:]:
            bj = boxes[j]
            if bj[0] > bi[2]:
                break
            if bj[1] > bi[3] or bj[3] < bi[1] or segs[i][0] == segs[j][0]:
                continue
            if _cross(segs[i][1], segs[i][2], segs[j][1], segs[j][2]):
                n += 1
    return n


# ---------------------------------------------------------------- the estimate

def threshold() -> dict:
    """The utilisation threshold in force and where it came from."""
    f = _home() / "routability.json"
    try:
        d = json.loads(f.read_text())
        if d.get("threshold"):
            return {"util": float(d["threshold"]), "source": f"calibrated from {d.get('samples', '?')} past runs"}
    except (OSError, ValueError):
        pass
    return {"util": DEFAULT_UTIL, "source": "uncalibrated default"}


def estimate(board_path, pitch_mm: float = 0.45, plane_nets=(), util_limit: float | None = None) -> dict:
    """pitch_mm: track width + clearance of the default net class. plane_nets: nets carried by a plane layer
    (the router drops vias into them, so they need no tracks)."""
    b = read_board(board_path)
    by_net: dict[str, list] = {}
    for p in b["pads"]:
        if p["net"]:
            by_net.setdefault(p["net"], []).append(p)
    routable = {n: ps for n, ps in by_net.items() if len(ps) >= 2 and n not in set(plane_nets)}
    n_planes = max(len(b["planes"]), 1 if plane_nets and len(b["copper"]) >= 4 else 0)
    signal_layers = max(1, len(b["copper"]) - n_planes)
    area_cm2 = b["area_mm2"] / 100.0
    pins = [p for ps in routable.values() for p in ps]
    density = len(pins) / (area_cm2 * signal_layers) if area_cm2 > 0 else math.inf

    # worst 10 x 10 mm window, sliding by half a window
    x0, y0, x1, y1 = b["bbox"]
    worst, worst_at = 0.0, None
    step = WINDOW_MM / 2
    y = y0
    while y < y1:
        x = x0
        while x < x1:
            k = sum(1 for p in pins if x <= p["x"] < x + WINDOW_MM and y <= p["y"] < y + WINDOW_MM)
            d = k / ((WINDOW_MM * WINDOW_MM / 100.0) * signal_layers)
            if d > worst:
                worst, worst_at = d, (round(x + WINDOW_MM / 2, 1), round(y + WINDOW_MM / 2, 1))
            x += step
        y += step

    segs, demand = [], 0.0
    for net, ps in routable.items():
        pts = list(dict.fromkeys((round(p["x"], 4), round(p["y"], 4)) for p in ps))
        for p, q in _mst(pts):
            segs.append((net, p, q))
            demand += abs(p[0] - q[0]) + abs(p[1] - q[1])
    capacity = b["area_mm2"] * signal_layers / pitch_mm if pitch_mm > 0 else math.inf
    util = demand / capacity if capacity else math.inf
    crossings = _crossings(segs)

    th = threshold() if util_limit is None else {"util": util_limit, "source": "given"}
    over = util > th["util"]
    sugg = {}
    if over and util > 0:
        ratio = util / th["util"]
        w, h = x1 - x0, y1 - y0
        s = math.sqrt(ratio)                             # demand held fixed: parts stay clustered when the board grows
        sugg["board_mm"] = [math.ceil(w * s), math.ceil(h * s)]
        need = len(b["copper"]) * ratio
        sugg["layers"] = int(math.ceil(need / 2) * 2) if len(b["copper"]) > 1 else 2
    return {
        "board_mm": [round(x1 - x0, 1), round(y1 - y0, 1)], "area_cm2": round(area_cm2, 2),
        "copper_layers": len(b["copper"]), "signal_layers": signal_layers,
        "nets": len(routable), "routable_pins": len(pins),
        "pin_density": round(density, 2), "worst_window": {"density": round(worst, 2), "center_mm": worst_at},
        "demand_mm": round(demand), "capacity_mm": round(capacity), "pitch_mm": pitch_mm,
        "utilisation": round(util, 3), "threshold": th["util"], "threshold_source": th["source"],
        "crossings": crossings, "crossings_per_layer": round(crossings / signal_layers, 1),
        "over": over, "suggest": sugg,
    }


def summary(r: dict) -> str:
    s = (f"{r['routable_pins']} pins on {r['nets']} nets, {r['pin_density']} pins/cm2 per signal layer "
         f"(worst 10 mm window {r['worst_window']['density']}), wiring {r['utilisation'] * 100:.0f}% of capacity, "
         f"{r['crossings']} ratsnest crossings")
    return s


def advice(r: dict) -> str:
    if not r["over"]:
        return ""
    bits = [f"wiring needs {r['utilisation'] * 100:.0f}% of the routing capacity; this rule fires above "
            f"{r['threshold'] * 100:.0f}% ({r['threshold_source']})"]
    s = r["suggest"]
    if s.get("board_mm"):
        bits.append(f"a board of about {s['board_mm'][0]} x {s['board_mm'][1]} mm would bring it under")
    if s.get("layers") and s["layers"] > r["copper_layers"]:
        bits.append(f"or {s['layers']} layers at the current size")
    return "; ".join(bits)


# ---------------------------------------------------------------- calibration from past runs

def calibrate(jobs_dir=None, write: bool = True) -> dict:
    """Sets the threshold just below the lowest utilisation at which Freerouting has left connections unrouted.
    Needs MIN_SAMPLES runs including at least one failure; until then the default stays and the report says why."""
    jobs = Path(jobs_dir) if jobs_dir else _home() / "jobs"
    samples = []
    for f in sorted(jobs.glob("*/out/routability.json")):
        try:
            r = json.loads(f.read_text())
            res = json.loads((f.parent.parent / "result.json").read_text())
        except (OSError, ValueError):
            continue
        routing = (res.get("metrics") or {}).get("routing")
        if routing is None:
            continue
        samples.append({"util": r["utilisation"], "failed": routing.get("unrouted", 0) > 0, "job": f.parent.parent.name})
    fails = sorted(s["util"] for s in samples if s["failed"])
    passes = sorted(s["util"] for s in samples if not s["failed"])
    out = {"samples": len(samples), "failed": len(fails), "passed": len(passes)}
    if len(samples) >= MIN_SAMPLES and fails:
        lo = fails[0]
        below = [u for u in passes if u < lo]
        out["threshold"] = round((max(below) + lo) / 2 if below else lo * 0.95, 3)
        out["note"] = f"lowest failing utilisation {lo:.3f}; highest passing below it {max(below):.3f}" if below \
            else f"lowest failing utilisation {lo:.3f}; no passing run below it"
    else:
        out["note"] = f"need {MIN_SAMPLES} runs with at least one routing failure; have {len(samples)} runs, {len(fails)} failures"
    if write and out.get("threshold"):
        (_home()).mkdir(parents=True, exist_ok=True)
        (_home() / "routability.json").write_text(json.dumps(out, indent=1))
    return out
