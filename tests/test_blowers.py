"""Physical interface checks for the two transverse airflow layouts."""
import math

import pytest

from make3d.cad import build_cad
from make3d.rotating_machines import compile_rotating_machine


def _example(family, count, **dimensions):
    return compile_rotating_machine({
        "family": family, "name": "blower_example",
        "dimensions_mm": {"length": None, "outer_diameter": None,
                          "shaft_diameter": None, "port_diameter": None, **dimensions},
        "counts": {"compressor_stages": None, "turbine_stages": None, "impeller_blades": count},
        "observations": [],
    })


@pytest.mark.parametrize("family, banks", [("centrifugal_blower", 1), ("crossflow_fan", 2)])
@pytest.mark.parametrize("count", [3, 36])
def test_impeller_counts_and_shaft_supports(family, banks, count):
    spec, report = _example(family, count)
    parts = {p["name"]: p for p in spec["parts"]}
    roles = {p["id"]: p["role"] for p in report["components"]}
    blades = [name for name in parts if "_blade_" in name]
    assert len(blades) == banks*count
    assert report["parameter_basis"]["counts"]["impeller_blades"] == "annotation"
    assert all(roles[name] == "rotating" for name in blades + ["main_shaft"])
    shaft = parts["main_shaft"]
    z0 = shaft["position"][2]
    z1 = z0 + shaft["parameters"]["height"]
    for side in ("front", "rear"):
        inner = parts[side+"_bearing_inner_race"]
        assert z0 < inner["position"][2] < z1-inner["parameters"]["height"]
        assert inner["parameters"]["inner_radius"] == shaft["parameters"]["radius"]
        assert roles[inner["name"]] == "rotating"
        assert roles[side+"_bearing_outer_race"] == "stationary"


def test_scroll_has_open_throat_tangential_exit_and_backward_vanes():
    import cadquery as cq

    spec, report = _example("centrifugal_blower", 11, length=410, outer_diameter=400,
                            shaft_diameter=48, port_diameter=104)
    parts = {p.name: p.shape for p in build_cad(spec)}
    r = report["dimensions_mm"]["outer_diameter"]/2
    intake = parts["bellmouth_inlet"]
    assert intake.isInside(cq.Vector(53, 0, .095*410))
    assert not intake.isInside(cq.Vector(51, 0, .095*410))
    for ratio in (0., .3, .9, 1.1, 1.35):
        point = cq.Vector(ratio*r, -.87*r, .34*410)
        assert not any(parts[key].isInside(point) for key in ("spiral_scroll", "outlet_flange"))
    vane = parts["impeller_blade_01"]
    assert vane.distance(parts["impeller_backplate"]) < 1e-6
    assert vane.distance(parts["impeller_shroud"]) < 1e-6
    assert vane.distance(parts["impeller_blade_02"]) > 1e-6
    assert vane.Center().y < 0
    assert parts["outlet_flange"].distance(parts["spiral_scroll"]) < 1e-6
    assert parts["front_bearing_stand"].distance(parts["front_bearing_housing"]) < 1e-6


def test_long_cage_blades_share_the_center_ring_and_clear_stabilizer():
    spec, report = _example("crossflow_fan", 21, length=880, outer_diameter=160, shaft_diameter=15)
    parts = {p.name: p.shape for p in build_cad(spec)}
    ring = parts["cage_center_ring"]
    for bank, end in (("a", "front"), ("b", "rear")):
        blade = parts[f"cage_{bank}_blade_01"]
        assert blade.distance(parts[end+"_cage_disk"]) < 1e-6
        assert blade.distance(ring) < 1e-6
        assert blade.distance(parts[f"cage_{bank}_blade_02"]) > 1e-6
        assert blade.Center().y > 0
        assert blade.BoundingBox().zlen > 300
    # Every angular position of the largest rotating disk clears the
    # stabilizer, including phases between the discrete blade tips.
    assert ring.distance(parts["vortex_stabilizer"]) >= report["clearance_mm"]["cage_to_stabilizer_radial_lower_bound"]
    assert math.isclose(ring.Center().z, 440, abs_tol=1e-6)
