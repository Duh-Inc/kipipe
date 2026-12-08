"""Placement benchmark on tiny hand-written boards: the scoring must be right before any number is believed."""
from kipipe import benchplace as bp

from test_routability import _board, fp


def _w(tmp_path, text):
    p = tmp_path / "h.kicad_pcb"
    p.write_text(text)
    return p


def test_hpwl_skips_ground_and_one_pad_nets():
    pos = [("A", 0, 0), ("A", 3, 4), ("GND", 0, 0), ("GND", 50, 50), ("LONE", 9, 9)]
    assert bp.hpwl(pos) == 7


def test_neighbour_agreement_ignores_mirroring():
    a = {f"R{i}": (i * 10.0, (i % 3) * 7.0) for i in range(8)}
    mirrored = {r: (100 - x, y) for r, (x, y) in a.items()}
    assert bp.neighbour_agreement(a, mirrored) == 1.0


def test_reads_human_positions_and_scores_a_board(tmp_path):
    parts = [fp("R1", 10, 10, 0, [("1", -1, 0, "A"), ("2", 1, 0, "B")]),
             fp("R2", 30, 10, 0, [("1", -1, 0, "B"), ("2", 1, 0, "C")]),
             fp("R3", 10, 30, 90, [("1", -1, 0, "C"), ("2", 1, 0, "A")]),
             fp("J1", 2, 20, 0, [("1", 0, -1, "A"), ("2", 0, 1, "C")])]
    path = _w(tmp_path, _board(parts, w=40, h=40))
    d = bp.read(path)
    assert {p["ref"] for p in d["parts"]} == {"R1", "R2", "R3", "J1"} and d["bbox"] == (0, 0, 40, 40)
    r = bp.bench(path, iterations=200)
    assert r["placed"] == 4 and r["error"] is None
    assert r["edge_hints"] == 1                     # J1 sits on the left edge, so the placer is told so
    assert r["hpwl_human_mm"] > 0 and r["hpwl_ratio"] is not None
    assert r == bp.bench(path, iterations=200) | {"seconds": r["seconds"]}   # same seed, same result


def test_ring_search_order_matches_a_full_sort():
    """The placer's candidate order must not change when it is generated ring by ring (placements stay identical)."""
    from kipipe.placer import _rings
    for cx, cy, g, steps in ((80.3, 49.7, 0.5, 40), (10.0, 10.0, 1.27, 12), (0.1, 0.2, 0.25, 30), (33.33, 7.77, 0.1, 25)):
        full = [(cx + i * g, cy + j * g) for i in range(-steps, steps + 1) for j in range(-steps, steps + 1)]
        full.sort(key=lambda c: abs(c[0] - cx) + abs(c[1] - cy))
        assert list(_rings(cx, cy, g, steps)) == full
