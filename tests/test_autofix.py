"""Deterministic fixes applied before any model sees an error (HANDOFF problem 5). No KiCad needed."""
import pytest

from kipipe import kicad_lib as kl
from kipipe.spec import pin_by_name


def P(num, name):
    return kl.Pin(number=num, name=name, etype="passive", x=0, y=0, angle=0, length=2.54, unit=1, style=0, hidden=False)


PINS = {"1": P("1", "GND"), "2": P("2", "VO"), "3": P("3", "VI"), "4": P("4", "~{RESET}"), "5": P("5", "SDA"),
        "6": P("6", "GND"), "7": P("7", "~")}


def test_unique_pin_name_becomes_its_number():
    assert pin_by_name(PINS, "SDA") == "5"
    assert pin_by_name(PINS, "vi") == "3"
    assert pin_by_name(PINS, "RESET") == "4" and pin_by_name(PINS, "/RESET") == "4"


def test_padded_number_is_fixed():
    assert pin_by_name(PINS, "02") == "2"


def test_ambiguous_or_unknown_names_are_left_for_the_designer():
    assert pin_by_name(PINS, "GND") is None        # two GND pins: which one is not obvious
    assert pin_by_name(PINS, "SCL") is None
    assert pin_by_name(PINS, "NC") is None
    assert pin_by_name(PINS, "~") is None           # unnamed pins never match


@pytest.fixture(autouse=True)
def _fresh_index():
    """The footprint-name index is cached; never let the fake libraries below leak into later tests."""
    kl._footprint_names.cache_clear()
    yield
    kl._footprint_names.cache_clear()


def _fp(d, name, pads):
    d.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f'  (pad "{p}" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))' for p in pads)
    (d / f"{name}.kicad_mod").write_text(f'(footprint "{name}"\n{body}\n)\n')


def _libs(tmp_path, monkeypatch):
    libs = {"Pkg_A": tmp_path / "Pkg_A.pretty", "Pkg_B": tmp_path / "Pkg_B.pretty", "Res": tmp_path / "Res.pretty"}
    _fp(libs["Pkg_A"], "SOT-23-ZZ", ["1", "2", "3"])
    _fp(libs["Pkg_A"], "TWIN-ZZ", ["1", "2"])
    _fp(libs["Pkg_B"], "TWIN-ZZ", ["1", "2"])
    _fp(libs["Pkg_B"], "SOT-23-5-ZZ", ["1", "2", "3", "4", "5"])
    _fp(libs["Res"], "R_0603_1608Metric_ZZ", ["1", "2"])
    _fp(libs["Res"], "R_0805_2012Metric_ZZ", ["1", "2"])
    monkeypatch.setattr(kl, "footprint_libs", lambda: libs)
    kl._footprint_names.cache_clear()


def test_footprint_moved_to_another_library_is_found(tmp_path, monkeypatch):
    _libs(tmp_path, monkeypatch)
    assert kl.relocate_footprint("Package_Old:SOT-23-ZZ", ["1", "2", "3"]) == "Pkg_A:SOT-23-ZZ"


def test_letter_case_and_stray_extension_are_fixed(tmp_path, monkeypatch):
    _libs(tmp_path, monkeypatch)
    assert kl.relocate_footprint("Res:R_0603_1608metric_zz", ["1", "2"]) == "Res:R_0603_1608Metric_ZZ"
    assert kl.relocate_footprint("Res:R_0603_1608Metric_ZZ.kicad_mod", ["1", "2"]) == "Res:R_0603_1608Metric_ZZ"


def test_no_guess_between_two_libraries_or_between_sizes(tmp_path, monkeypatch):
    _libs(tmp_path, monkeypatch)
    assert kl.relocate_footprint("Other:TWIN-ZZ", ["1", "2"]) is None          # in two libraries
    assert kl.relocate_footprint("Res:R_0604_1608Metric_ZZ", ["1", "2"]) is None  # never fuzzy


def test_footprint_without_a_pad_for_every_pin_is_refused(tmp_path, monkeypatch):
    _libs(tmp_path, monkeypatch)
    assert kl.relocate_footprint("Package_Old:SOT-23-ZZ", ["1", "2", "3", "4"]) is None
