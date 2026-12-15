"""Geometric and assembly contracts for the power conversion templates."""

import math

import pytest

from make3d.cad import build_cad
from make3d.rotating_machines import compile_rotating_machine


def _model(family, *, stages=None, blades=None, dimensions=None):
    return compile_rotating_machine({
        "family": family, "name": "Concept_"+family,
        "dimensions_mm": {"length": None, "outer_diameter": None, "shaft_diameter": None,
                          "port_diameter": None, **(dimensions or {})},
        "counts": {"compressor_stages": None, "turbine_stages": stages, "impeller_blades": blades},
        "observations": [],
    })


def _parts(spec):
    return {part["name"]: part for part in spec["parts"]}


@pytest.mark.parametrize("stages", [1, 3, 6])
def test_steam_stages_nozzle_before_each_rotor(stages):
    spec, report = _model("steam_turbine", stages=stages)
    parts = _parts(spec)
    roles = {row["id"]: row["role"] for row in report["components"]}
    assert report["parameter_basis"]["counts"]["turbine_stages"] == "annotation"
    assert report["counts"]["compressor_stages"] is None
    assert sum(name.endswith("_disk") for name in parts) == stages
    span = []
    for i in range(stages):
        group = f"steam_{i+1:02d}"
        stator, blades, disk = (parts[group+s] for s in ("_nozzles", "_blades", "_disk"))
        assert roles[stator["name"]] == "stationary"
        assert roles[blades["name"]] == roles[disk["name"]] == "rotating"
        assert stator["position"][2] < blades["position"][2] == disk["position"][2]
        params = blades["parameters"]
        assert params["stagger_root_deg"] != params["stagger_tip_deg"]
        assert params["tip_radius"] < parts[f"cylinder_{i+1:02d}"]["parameters"]["inner_radius"]
        span.append(params["tip_radius"] - params["root_radius"])
    assert all(a < b for a, b in zip(span, span[1:]))


@pytest.mark.parametrize("blades", [3, 12, 36])
def test_two_overhung_wheels_share_one_shaft(blades):
    spec, report = _model("turbocharger", blades=blades)
    parts = _parts(spec)
    assert report["counts"]["impeller_blades"] == blades
    assert sum(name.startswith("compressor_blade_") for name in parts) == blades
    assert sum(name.startswith("exhaust_blade_") for name in parts) == 11
    assert parts["compressor_blade_01"]["rotation"][0] == 0
    assert parts["exhaust_blade_01"]["rotation"][0] == 180
    z = [parts[k]["position"][2] for k in ("compressor_wheel", "front_bearing_inner_race",
                                           "rear_bearing_inner_race", "exhaust_wheel")]
    assert z == sorted(z)
    for name in ("compressor_wheel", "exhaust_wheel", "front_bearing_inner_race", "rear_bearing_inner_race"):
        assert parts[name]["parameters"]["inner_radius"] == parts["main_shaft"]["parameters"]["radius"]


def _solids(spec, *names):
    selected = [p for p in spec["parts"] if p["name"] in names]
    return {p.name: p.shape for p in build_cad({**spec, "parts": selected})}


@pytest.mark.parametrize("family", ["steam_turbine", "turbocharger"])
def test_shell_has_open_through_ports(family):
    import cadquery as cq

    spec, report = _model(family)
    radius = report["dimensions_mm"]["outer_diameter"]/2
    pairs = ([("steam_inlet_chest", "steam_inlet_branch", .68), ("exhaust_hood_chest", "exhaust_hood_branch", 1.)]
             if family=="steam_turbine" else
             [("compressor_scroll", "compressor_port", 1.), ("exhaust_scroll", "exhaust_port", .94)])
    parts = _parts(spec)
    for shell, branch, ratio in pairs:
        shapes = _solids(spec, shell, branch)
        a, b = shapes[shell], shapes[branch]
        assert a.distance(b) < 1e-5
        assert a.intersect(b).Volume() < 1e-5
        start = cq.Vector(*parts[branch]["position"])
        theta = math.radians(parts[branch]["rotation"][2])
        direction = cq.Vector(math.cos(theta), math.sin(theta), 0)
        offset = abs(start.x*direction.y - start.y*direction.x)
        throat = math.sqrt((ratio*radius)**2-offset**2)-start.dot(direction)
        for k in range(-5, 6):
            probe = start + direction.multiply(throat+k*.015*radius)
            assert not a.isInside(probe) and not b.isInside(probe)


def test_turbo_blades_join_backplate_and_clear_adjacent_at_highest_count():
    spec, _ = _model("turbocharger", blades=36,
                     dimensions={"length": 180., "outer_diameter": 180., "shaft_diameter": 48.})
    solids = _solids(spec, "compressor_blade_01", "compressor_blade_02", "compressor_wheel")
    first = solids["compressor_blade_01"]
    assert first.distance(solids["compressor_blade_02"]) > 0
    assert first.distance(solids["compressor_wheel"]) < 1e-5
    assert first.intersect(solids["compressor_wheel"]).Volume() < 1e-5
    # The meridional trim must have removed stock on the discharge side.
    assert any(f.geomType()=="CYLINDER" for f in first.Faces())


def _assert_seated(solids, part, support):
    """A line or point touch and an interference fit must both fail."""
    a, b = solids[part], solids[support]
    assert a.distance(b) < 1e-5, (part, support)
    assert abs(a.intersect(b).Volume()) < 1e-5, (part, support)
    shared = a.Shells()[0].intersect(b.Shells()[0])
    assert shared.Area() > 1e-4, (part, support)


def test_steam_nozzle_and_blade_seats_have_finite_contact_area():
    spec, _ = _model("steam_turbine", stages=2)
    solids = {p.name: p.shape for p in build_cad(spec)}
    for i in (1, 2):
        stage = f"steam_{i:02d}"
        shell = f"cylinder_{i:02d}"
        nozzle, blade = stage+"_nozzles_000", stage+"_blades_000"
        for part, support in [(nozzle, stage+"_diaphragm"), (nozzle, stage+"_carrier"),
                              (stage+"_carrier", shell), (blade, stage+"_disk"),
                              (stage+"_disk", "main_shaft")]:
            _assert_seated(solids, part, support)
        assert solids[blade].distance(solids[shell]) > 0
        assert solids[blade].distance(solids[nozzle]) > 0
        assert solids[stage+"_diaphragm"].distance(solids["main_shaft"]) > 0
    for part, support in [("joint_01", "cylinder_01"), ("joint_01", "cylinder_02"),
                          ("joint_01_studs_000", "joint_01"), ("joint_01_studs_000", "cylinder_02"),
                          ("steam_inlet_branch", "steam_inlet_branch_flange"),
                          ("exhaust_hood_branch", "exhaust_hood_branch_flange")]:
        _assert_seated(solids, part, support)


def test_turbocharger_conical_seats_and_sleeves_at_both_ends():
    spec, _ = _model("turbocharger")
    solids = {p.name: p.shape for p in build_cad(spec)}
    for prefix, bearing in (("compressor_", "front_"), ("exhaust_", "rear_")):
        for part, support in [("blade_01", "hub"), ("blade_01", "wheel"), ("hub", "wheel"),
                              ("retainer", "hub"), ("wheel", "spacer"), ("port", "port_flange"),
                              ("clamp", "back"), ("clamp_heads_000", "clamp"),
                              ("clamp_heads_000", "back"), ("back", "scroll")]:
            _assert_seated(solids, prefix+part, prefix+support)
        _assert_seated(solids, prefix+"hub", "main_shaft")
        _assert_seated(solids, prefix+"wheel", "main_shaft")
        _assert_seated(solids, prefix+"spacer", bearing+"bearing_inner_race")
        _assert_seated(solids, prefix+"back", "bearing_cartridge")
        assert solids[prefix+"spacer"].distance(solids[prefix+"back"]) > 0
        assert solids[prefix+"wheel"].distance(solids[prefix+"back"]) > 0
