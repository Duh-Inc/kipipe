"""Switching-regulator proximity rules from the netlist alone (HANDOFF problem 9). No KiCad needed."""
from kipipe import placer


def part(ref, nets):
    g = placer.Geo(-1, -1, 1, 1, [(n, i * 1.0, 0.0) for i, n in enumerate(nets)])
    return placer.Part(ref, {r: g for r in placer.ROTS})


def buck():
    # U1: 1 VIN, 2 GND, 3 SW, 4 FB, 5 BOOT, 6 EN
    nets = {"U1": ["VIN", "GND", "SW", "FB", "BOOT", "VIN"], "L1": ["SW", "+5V"], "C1": ["VIN", "GND"],
            "C2": ["VIN", "GND"], "C3": ["BOOT", "SW"], "C4": ["+5V", "GND"], "R1": ["+5V", "FB"], "R2": ["FB", "GND"],
            "D1": ["SW", "GND"], "U2": ["+5V", "GND", "X", "Y", "Z", "W"]}
    parts = {r: part(r, n) for r, n in nets.items()}
    pads = {r: [str(i + 1) for i in range(len(n))] for r, n in nets.items()}
    want = {"U1": {"symbol": "Regulator_Switching:TPS54202DDC"}, "U2": {"symbol": "MCU_Module:Something"}}
    return parts, want, pads, {"U1": ["1", "6"]}


def test_hot_loop_and_input_caps_are_pinned_to_the_right_pads():
    parts, want, pads, power = buck()
    rules = {r: (t, pads[t][i], mm, why) for r, t, i, mm, _, why in placer.switcher_rules(parts, want, pads, power)}
    assert rules["L1"][:2] == ("U1", "3") and rules["D1"][:2] == ("U1", "3") and rules["C3"][:2] == ("U1", "3")
    assert rules["C1"][:2] == ("U1", "1") and rules["C2"][:2] == ("U1", "1")
    assert {"C4", "R1", "R2", "U2"}.isdisjoint(rules)        # output cap and feedback are not in the hot loop
    assert sorted(mm for t, p, mm, _ in rules.values() if p == "3") == [3.0, 4.5, 6.0]


def test_designer_rules_win_and_other_ics_are_left_alone():
    parts, want, pads, power = buck()
    rules = placer.switcher_rules(parts, want, pads, power, skip={"L1"})
    assert "L1" not in {r[0] for r in rules}
    want["U1"]["symbol"] = "Regulator_Linear:AMS1117-3.3"
    assert placer.switcher_rules(parts, want, pads, power) == []
