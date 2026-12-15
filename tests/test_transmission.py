"""Validate the actual interfaces, not just a count in the report."""

import json
import math

import pytest

from make3d.cad import build_cad
from make3d.rotating_machines import compile_rotating_machine
from make3d.rotor_assembly import shaft_layouts
from make3d.sketch_dynamics import MATERIAL, _shaft
from make3d.transmission import keyed_beam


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
    assert parts["main_shaft"].distance(parts["driven_shaft"]) == pytest.approx(
        report["clearance_mm"]["coupling_shaft_gap_axial"])
    washer = parts["coupling_washer_000"]
    assert washer.distance(parts["driven_hub"]) >= report["clearance_mm"]["coupling_retainer_standoff"]
    assert washer.BoundingBox().zmin - bush.BoundingBox().zmax == pytest.approx(0, abs=1e-6)
    assert washer.distance(bush) < 1e-6
    assert washer.distance(parts["coupling_nut_01"]) < 1e-6
    assert any("连续等效主轴" in note for note in report["assumptions"])


@pytest.mark.parametrize("family,counts", [
    ("v_belt_pulley", {"belt_grooves": 9}),
    ("pin_coupling", {"pins": 3}),
    ("flywheel", {"spokes": 2}),
])
def test_counts_are_checked_before_export(family, counts):
    with pytest.raises(ValueError, match=next(iter(counts))):
        _compile(family, **counts)


@pytest.mark.parametrize("family", ["flywheel", "v_belt_pulley", "pin_coupling"])
def test_rotor_and_support_are_each_face_connected_without_duplicate_volume(family):
    spec, report = _compile(family)
    parts = build_cad(spec)
    roles = {c["id"]: c["role"] for c in report["components"]}
    rolling = {c["id"]: c["rolling_between"] for c in report["components"] if "rolling_between" in c}
    by_name = {p.name: p.shape for p in parts}
    for roller in (p for p in parts if p.group in rolling):
        for race in rolling[roller.group]:
            assert roller.shape.distance(by_name[race]) < 1e-6
    assert by_name["front_bearing_outer_race"].distance(by_name["front_bearing_inner_race"]) > 0
    for role in ("stationary", "rotating"):
        # Bearing rollers, if supplied, are rolling interfaces, not fused members.
        group = [p.shape for p in parts if roles[p.group] == role and p.group not in rolling]
        union = group[0].fuse(*group[1:])
        assert union.isValid() and len(union.Solids()) == 1
        # A Boolean union loses volume at each interior overlap.
        assert union.Volume() == pytest.approx(sum(s.Volume() for s in group), rel=1e-8)
    keyed = [("main_shaft", "driving_hub"), ("driven_shaft", "driven_hub")] if family == "pin_coupling" else [
        ("main_shaft", "pulley_hub" if family == "v_belt_pulley" else "flywheel_hub")]
    for shaft, hub in keyed:
        key = by_name[hub + "_key"]
        for host in (by_name[shaft], by_name[hub]):
            assert len(host.fuse(key).Solids()) == 1
        assert report["clearance_mm"][hub + "_key_top"] > 0


def test_two_keyed_shaft_ends_share_one_mass_calibrated_beam(tmp_path):
    spec, machine = _compile("pin_coupling")
    parts = build_cad(spec)
    beam = keyed_beam(spec["parts"], "pin_coupling")
    assert beam["parameters"]["height"] == pytest.approx(machine["dimensions_mm"]["length"])
    roles = {c["id"]: c["role"] for c in machine["components"]}
    records = []
    for p in parts:
        centroid = p.shape.Center().toTuple()
        record = {"name": p.name, "group": p.group, "volume_mm3": p.shape.Volume(),
                  "axial_inertia": {"centroid_mm": centroid, "polar_per_mass_mm2": 100,
                                    "diametral_per_mass_mm2": 50}}
        records.append(record)
    path = tmp_path / "bom.json"
    path.write_text(json.dumps({"units": "mm", "parts": records}), encoding="utf-8")
    receipt = {"workflow": "rotating_machine", "machine": machine, "spec": spec, "files": {"bom": path}}
    density = MATERIAL["density_kg_m3"]
    layouts, audit = shaft_layouts(receipt, [beam], density)
    shafts = [s for s in audit["solids"] if s.get("method") == "distributed-beam"]
    assert {s["name"] for s in shafts} == {"main_shaft", "driven_shaft"}
    assert all(s["shaft"] == "main_shaft" for s in shafts)
    assert len(layouts["main_shaft"]["supports"]) == 2
    source = _shaft(beam, 32, layouts["main_shaft"])["source"]
    expected = sum(r["volume_mm3"] for r in records if roles[r["group"]] == "rotating")
    assert source["mass_kg"] == pytest.approx(expected * density * 1e-9, rel=1e-10)
