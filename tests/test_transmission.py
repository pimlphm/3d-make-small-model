"""Validate the actual interfaces, not just a count in the report."""

import math

import pytest

from make3d.cad import build_cad
from make3d.rotating_machines import compile_rotating_machine


def _compile(family, **counts):
    spec, report = compile_rotating_machine({
        "name": "DriveTest", "family": family,
        "dimensions_mm": dict(length=None, outer_diameter=None, shaft_diameter=None, port_diameter=None),
        "counts": dict(compressor_stages=None, turbine_stages=None, impeller_blades=None, **counts),
        "observations": [],
    })
    for key, value in counts.items():
        assert report["counts"][key] == value
        assert report["parameter_basis"]["counts"][key] == "annotation"
    return spec, report


def test_pulley_grooves_follow_the_selected_count():
    spec, report = _compile("v_belt_pulley", belt_grooves=8)
    rim = next(p for p in spec["parts"] if p["name"] == "pulley_grooved_rim")
    profile = rim["parameters"]["profile"]
    r = report["dimensions_mm"]["outer_diameter"] / 2
    flanks = [(a, b) for a, b in zip(profile, profile[1:]) if a[0] == r and b[0] < r and b[1] > a[1]]
    # Exclude the bevel on the end face.
    assert len(flanks[:-1]) == 8
    for a, b in flanks[:-1]:
        assert (b[1] - a[1]) / (r - b[0]) == pytest.approx(math.tan(math.radians(20)))


def test_spoke_seats_on_both_cylinders_without_crossing_the_next_arm():
    spec, _ = _compile("flywheel", spokes=12)
    parts = {p.name: p.shape for p in build_cad(spec)}
    arms = [s for n, s in parts.items() if n.startswith("flywheel_spoke_")]
    assert len(arms) == 12
    assert arms[0].distance(arms[1]) > 0
    for name in ("flywheel_hub", "flywheel_rim"):
        assert arms[0].distance(parts[name]) < 1e-6
        assert arms[0].intersect(parts[name]).Volume() < 1e-6


def test_sleeved_pin_bridges_the_flange_gap():
    spec, report = _compile("pin_coupling", pins=8)
    parts = {p.name: p.shape for p in build_cad(spec)}
    assert len([name for name in parts if name.startswith("coupling_bush_")]) == 8
    assert parts["driving_hub"].distance(parts["driven_hub"]) == pytest.approx(
        report["clearance_mm"]["coupling_flange_gap_axial"])
    pin = parts["coupling_pin_000"]
    bush = parts["coupling_bush_000"]
    assert pin.distance(parts["driving_hub"]) < 1e-6
    assert pin.distance(bush) < 1e-6
    assert bush.distance(parts["driven_hub"]) < 1e-6
    assert pin.distance(parts["driven_hub"]) > 0
    assert any("连续等效主轴" in note for note in report["assumptions"])


@pytest.mark.parametrize("family,counts", [
    ("v_belt_pulley", {"belt_grooves": 9}),
    ("pin_coupling", {"pins": 3}),
    ("flywheel", {"spokes": 2}),
])
def test_counts_are_checked_before_export(family, counts):
    with pytest.raises(ValueError, match=next(iter(counts))):
        _compile(family, **counts)

