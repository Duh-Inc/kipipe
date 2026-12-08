"""The switching-regulator rule on a real board build (KiCad + Freerouting, like test_determinism)."""
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FIX
from test_determinism import _jar


@pytest.mark.skipif(not shutil.which("java") or not _jar(), reason="needs Java and the Freerouting jar")
def test_buck_hot_loop_parts_sit_next_to_the_switch_pin(tmp_path, monkeypatch):
    from kipipe import routability as ra
    monkeypatch.setenv("KIPIPE_FREEROUTING_JAR", _jar())
    r = subprocess.run([sys.executable, "-m", "kipipe.cli", "run", "--spec", str(FIX / "specs" / "buck_lm2596.json"),
                        "--flags", "", "--out", str(tmp_path / "run")], capture_output=True, text=True, timeout=900,
                       cwd=Path(__file__).parent.parent)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    log = "".join(f.read_text() for f in (tmp_path / "run").rglob("log.txt"))
    assert "switching regulator:" in log, log[-3000:]
    pads = ra.read_board(next((tmp_path / "run").rglob("*.kicad_pcb")))["pads"]
    at = {(p["ref"], p["pad"]): (p["x"], p["y"]) for p in pads}
    sw = at[("U1", "2")]
    for ref in ("L1", "D1"):
        d = min(math.dist(sw, xy) for (rr, _), xy in at.items() if rr == ref)
        assert d < 3.0 + 4.0, f"{ref} is {d:.1f} mm from the switch pin"     # rule is pad to pad, 3 mm; allow pad size
    vin = at[("U1", "1")]
    assert min(math.dist(vin, xy) for (rr, _), xy in at.items() if rr == "C1") < 3.0 + 4.0
