"""ERC downgrade rules, without KiCad: each rule must fire only in its narrow case."""
from kipipe.pipeline import erc_downgrade

SPEC = {
    "components": [{"ref": "U1", "symbol": "Power_Management:LM66100DCK", "value": "LM66100"},
                   {"ref": "U2", "symbol": "Power_Management:LM66100DCK", "value": "LM66100"},
                   {"ref": "U3", "symbol": "Regulator_Linear:AMS1117-3.3", "value": "AMS1117-3.3"},
                   {"ref": "U4", "symbol": "Regulator_Linear:AMS1117-3.3", "value": "AMS1117-3.3"}],
    "nets": {"TX": ["J1.7"], "SDA": ["J1.5", "J2.1"], "+5V": ["U1.6", "U2.6"]},
}


def v(desc, *items, typ=""):
    return {"type": typ, "severity": "error", "description": desc, "items": [{"description": d} for d in items]}


def test_label_on_a_one_pin_net_is_downgraded():
    assert erc_downgrade(v("Label not connected to anything", "Label 'TX'", typ="label_dangling"), SPEC) == "single_pin_label"


def test_label_on_a_multi_pin_net_or_unknown_net_still_fails():
    assert erc_downgrade(v("Label not connected to anything", "Label 'SDA'", typ="label_dangling"), SPEC) is None
    assert erc_downgrade(v("Label not connected to anything", "Label 'STRAY'", typ="label_dangling"), SPEC) is None


def test_power_or_needs_every_pin_on_a_recognised_part():
    ok = v("Pins of type Power output and Power output are connected", "Symbol U1 Pin 6 [VOUT]", "Symbol U2 Pin 6 [VOUT]")
    bad = v("Pins of type Power output and Power output are connected", "Symbol U3 Pin 2 [VO]", "Symbol U4 Pin 2 [VO]")
    mixed = v("Pins of type Power output and Power output are connected", "Symbol U1 Pin 6 [VOUT]", "Symbol U3 Pin 2 [VO]")
    assert erc_downgrade(ok, SPEC) == "power_or"
    assert erc_downgrade(bad, SPEC) is None and erc_downgrade(mixed, SPEC) is None


def test_undriven_power_pin_only_downgraded_when_wired():
    wired = v("Input Power pin not driven by any Output Power pins", "Symbol U1 Pin 6 [VOUT]", typ="power_pin_not_driven")
    floating = v("Input Power pin not driven by any Output Power pins", "Symbol U3 Pin 3 [VI]", typ="power_pin_not_driven")
    assert erc_downgrade(wired, SPEC) == "pwr_flag"
    assert erc_downgrade(floating, SPEC) is None


def test_other_errors_are_left_alone():
    assert erc_downgrade(v("Pin not connected", "Symbol U1 Pin 1", typ="pin_not_connected"), SPEC) is None
