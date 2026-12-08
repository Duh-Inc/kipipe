"""Routability estimate: pure Python, no KiCad needed. Boards are written by hand so every answer is known."""
import json

import pytest

from kipipe import routability as ra


def _board(fps, w=50, h=40, layers=2, plane=False, new_net_format=False):
    cu = ['(0 "F.Cu" signal)', '(31 "B.Cu" signal)']
    if layers == 4:
        cu = ['(0 "F.Cu" signal)', f'(1 "In1.Cu" {"power" if plane else "signal"})', '(2 "In2.Cu" signal)', '(31 "B.Cu" signal)']
    nets = sorted({n for _, _, _, pads in fps for _, _, _, n in pads if n})
    num = {n: i + 1 for i, n in enumerate(nets)}
    out = ['(kicad_pcb (version 20240108) (generator "test")', f'  (layers {" ".join(cu)} (44 "Edge.Cuts" user))',
           f'  (gr_rect (start 0 0) (end {w} {h}) (layer "Edge.Cuts"))']
    for f in fps:
        ref, (x, y, rot), pads = f[0], f[1], f[3] if len(f) > 3 else f[2]
        out.append(f'  (footprint "Test:X" (layer "F.Cu") (at {x} {y} {rot})')
        out.append(f'    (property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))')
        for name, dx, dy, net in pads:
            n = "" if not net else (f'(net "{net}")' if new_net_format else f'(net {num[net]} "{net}")')
            out.append(f'    (pad "{name}" smd rect (at {dx} {dy}) (size 1 1) (layers "F.Cu") {n})')
        out.append('  )')
    out.append(')')
    return "\n".join(out)


def _write(tmp_path, text, name="b.kicad_pcb"):
    p = tmp_path / name
    p.write_text(text)
    return p


def fp(ref, x, y, rot, pads):
    return (ref, (x, y, rot), None, pads)


def test_single_pad_nets_and_unconnected_pads_do_not_count(tmp_path):
    b = _write(tmp_path, _board([fp("R1", 10, 10, 0, [("1", -1, 0, "A"), ("2", 1, 0, "LONE")]),
                                 fp("R2", 30, 10, 0, [("1", -1, 0, "A"), ("2", 1, 0, None)])]))
    r = ra.estimate(b)
    assert r["nets"] == 1 and r["routable_pins"] == 2
    assert r["demand_mm"] == 20          # pads at x = 9 and x = 29


def test_footprint_rotation_moves_pads(tmp_path):
    # pad at +5 mm x, footprint turned 90 degrees: KiCad puts it at -5 mm y (y points down)
    pads = ra.read_board(_write(tmp_path, _board([fp("U1", 20, 20, 90, [("1", 5, 0, "A")])])))["pads"]
    assert pads[0]["x"] == pytest.approx(20) and pads[0]["y"] == pytest.approx(15)


def test_new_style_net_entries_are_read(tmp_path):
    b = _write(tmp_path, _board([fp("R1", 10, 10, 0, [("1", 0, 0, "A")]), fp("R2", 20, 10, 0, [("1", 0, 0, "A")])],
                                new_net_format=True))
    assert ra.estimate(b)["nets"] == 1


def test_crossing_nets_are_counted_once_and_same_net_never(tmp_path):
    fps = [fp("A1", 10, 10, 0, [("1", 0, 0, "X")]), fp("A2", 30, 30, 0, [("1", 0, 0, "X")]),
           fp("B1", 10, 30, 0, [("1", 0, 0, "Y")]), fp("B2", 30, 10, 0, [("1", 0, 0, "Y")])]
    assert ra.estimate(_write(tmp_path, _board(fps)))["crossings"] == 1
    parallel = [fp("A1", 10, 10, 0, [("1", 0, 0, "X")]), fp("A2", 30, 10, 0, [("1", 0, 0, "X")]),
                fp("B1", 10, 20, 0, [("1", 0, 0, "Y")]), fp("B2", 30, 20, 0, [("1", 0, 0, "Y")])]
    assert ra.estimate(_write(tmp_path, _board(parallel), "p.kicad_pcb"))["crossings"] == 0


def test_plane_layer_and_plane_net_are_taken_out(tmp_path):
    fps = [fp("R1", 10, 10, 0, [("1", 0, 0, "GND"), ("2", 2, 0, "S")]),
           fp("R2", 30, 10, 0, [("1", 0, 0, "GND"), ("2", 2, 0, "S")])]
    r = ra.estimate(_write(tmp_path, _board(fps, layers=4, plane=True)), plane_nets=["GND"])
    assert r["copper_layers"] == 4 and r["signal_layers"] == 3
    assert r["nets"] == 1                 # GND rides the plane


def test_dense_board_fires_and_suggests_a_size_that_clears_it(tmp_path):
    fps = []
    for i in range(12):                   # 12 two-pin nets spread corner to corner on a small board
        fps.append(fp(f"L{i}", 2, 2 + i * 1.5, 0, [("1", 0, 0, f"N{i}")]))
        fps.append(fp(f"R{i}", 18, 2 + ((i * 7) % 12) * 1.5, 0, [("1", 0, 0, f"N{i}")]))
    b = _write(tmp_path, _board(fps, w=20, h=20))
    r = ra.estimate(b, util_limit=0.05)
    assert r["over"] and r["suggest"]["board_mm"][0] > 20 and r["crossings"] > 0
    assert "this rule fires above 5%" in ra.advice(r)
    w, h = r["suggest"]["board_mm"]
    # same demand on the suggested area lands at or under the limit
    assert r["demand_mm"] / (w * h * r["signal_layers"] / r["pitch_mm"]) <= 0.05 + 1e-9
    assert not ra.estimate(b, util_limit=0.99)["over"]


def test_default_threshold_is_labelled_uncalibrated(tmp_path, monkeypatch):
    monkeypatch.setenv("KIPIPE_HOME", str(tmp_path))
    assert ra.threshold() == {"util": ra.DEFAULT_UTIL, "source": "uncalibrated default"}


def test_calibration_needs_a_failure_then_sits_between_pass_and_fail(tmp_path, monkeypatch):
    monkeypatch.setenv("KIPIPE_HOME", str(tmp_path))

    def job(name, util, unrouted):
        d = tmp_path / "jobs" / name / "out"
        d.mkdir(parents=True)
        (d / "routability.json").write_text(json.dumps({"utilisation": util}))
        (d.parent / "result.json").write_text(json.dumps({"metrics": {"routing": {"unrouted": unrouted}}}))

    for i, u in enumerate([0.10, 0.20, 0.30, 0.25]):
        job(f"ok{i}", u, 0)
    c = ra.calibrate()
    assert "threshold" not in c and "at least one routing failure" in c["note"]
    job("bad", 0.40, 3)
    c = ra.calibrate()
    assert c["threshold"] == pytest.approx(0.35)
    assert ra.threshold() == {"util": 0.35, "source": "calibrated from 5 past runs"}


def test_kicad5_module_and_unquoted_nets_are_read(tmp_path):
    text = """(kicad_pcb (version 20171130) (host pcbnew 5.1.6)
  (layers (0 F.Cu signal) (31 B.Cu signal) (44 Edge.Cuts user))
  (gr_line (start 0 0) (end 40 0) (layer Edge.Cuts) (width 0.05))
  (gr_line (start 40 0) (end 40 30) (layer Edge.Cuts) (width 0.05))
  (gr_line (start 40 30) (end 0 30) (layer Edge.Cuts) (width 0.05))
  (gr_line (start 0 30) (end 0 0) (layer Edge.Cuts) (width 0.05))
  (module Resistor_SMD:R_0603 (layer F.Cu) (at 10 10)
    (fp_text reference R1 (at 0 0) (layer F.SilkS))
    (pad 1 smd rect (at -1 0) (size 1 1) (layers F.Cu) (net 1 SIG))
    (pad 2 smd rect (at 1 0) (size 1 1) (layers F.Cu) (net 2 GND)))
  (module Resistor_SMD:R_0603 (layer F.Cu) (at 30 10)
    (fp_text reference R2 (at 0 0) (layer F.SilkS))
    (pad 1 smd rect (at -1 0) (size 1 1) (layers F.Cu) (net 1 SIG))
    (pad 2 smd rect (at 1 0) (size 1 1) (layers F.Cu) (net 2 GND))))
"""
    r = ra.estimate(_write(tmp_path, text))
    assert r["nets"] == 2 and r["routable_pins"] == 4 and r["board_mm"] == [40, 30]


def test_outline_drawn_inside_a_footprint_and_a_small_cutout(tmp_path):
    text = """(kicad_pcb (version 20240108) (generator "test")
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (gr_poly (pts (xy 40 45) (xy 42 45) (xy 42 47) (xy 40 47)) (layer "Edge.Cuts"))
  (footprint "Outline:Board" (layer "F.Cu") (at 50 50 90)
    (property "Reference" "BRD1" (at 0 0 0) (layer "F.SilkS"))
    (fp_rect (start -20 -40) (end 20 40) (layer "Edge.Cuts")))
)
"""
    r = ra.estimate(_write(tmp_path, text))
    assert r["board_mm"] == [80, 40]          # the footprint outline, turned 90 degrees, not the 2 mm cutout
