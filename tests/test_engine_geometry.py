"""Geometry checks for profiled silhouettes and connected cambered engine rows."""
import copy
import math

import pytest

from make3d.cad import build_cad, validate_cad
from make3d.engine_geometry import _curve, compile_engine_geometry


def recipe():
    return {"name": "profiled_test", "model_kind": "turbofan", "length_mm": 800,
            "diameter_mm": 400, "compressor_stages": 2, "turbine_stages": 1,
            "fan_blade_count": 6, "compressor_blade_count": 6, "turbine_blade_count": 6,
            "core_ratio": .45, "shaft_ratio": .05, "rear_ratio": .30,
            "compressor_start_fraction": .28, "compressor_end_fraction": .44,
            "turbine_start_fraction": .70, "turbine_end_fraction": .78,
            "assumptions": ["Test dimensions are supplied observations."]}


def profile():
    return {"stations": [
        {"z": 0, "outer_radius": .79}, {"z": .074, "outer_radius": 1},
        {"z": .167, "outer_radius": .99, "core_radius": .165},
        {"z": .25, "outer_radius": .975, "core_radius": .44},
        {"z": .5, "outer_radius": .84, "core_radius": .40},
        {"z": .58, "outer_radius": .79, "core_radius": .49},
        {"z": .68, "outer_radius": .71, "core_radius": .44},
        {"z": .84, "outer_radius": .52, "core_radius": .205},
        {"z": .944, "outer_radius": .37, "core_radius": .14},
        {"z": 1, "outer_radius": .30}],
        "blade_bands": {"fan": [.115], "compressor": [.282, .441], "turbine": [.74]}}


def test_profile_interpolation_retains_measured_stations_without_radius_overshoot():
    anchors = [(0, .79), (.074, 1), (.5, .84), (1, .3)]
    sampled = _curve(anchors)
    assert all(a in sampled for a in anchors)
    assert max(r for _, r in sampled) == 1
    assert min(r for _, r in sampled) == .3
    assert all(a[0] < b[0] for a, b in zip(sampled, sampled[1:]))


def test_observed_centers_and_counts_preserved_and_no_transparent_casings():
    model = compile_engine_geometry(recipe(), profile())
    assert validate_cad(model) == model
    parts = {p["name"]: p for p in model["parts"]}
    assert parts["compressor_rotor_1"]["position"][2] == pytest.approx(.282 * 800)
    assert parts["compressor_rotor_2"]["position"][2] == pytest.approx(.441 * 800)
    assert parts["turbine_rotor_1"]["position"][2] == pytest.approx(.74 * 800)
    for name in ("fan_rotor", "compressor_rotor_1", "compressor_rotor_2", "turbine_rotor_1"):
        assert parts[name]["parameters"]["count"] == 6
        assert parts[name]["operation"] == "airfoil_blade_row"
    for name in ("outer_casing", "core_casing", "combustor_outer", "combustor_inner"):
        assert parts[name]["parameters"]["angle"] == 360
        assert parts[name]["color"][3] == 1
    outline = parts["outer_casing"]["parameters"]["profile"]
    assert max(r for r, _ in outline) == 200
    assert min(z for _, z in outline) == 0
    assert max(z for _, z in outline) == 800
    assert outline[len(outline) // 2 - 1][0] == pytest.approx(60)


@pytest.mark.parametrize("mutate", [
    lambda p: p["blade_bands"].update(compressor=[.28]),
    lambda p: p["blade_bands"].update(compressor=[.44, .28]),
    lambda p: p["stations"][0].update(z=.02),
    lambda p: p["stations"][3].update(core_radius=.99),
    lambda p: p["stations"][3].update(outer_radius=float("nan")),
])
def test_inconsistent_image_constraints_fail_instead_of_silent_shape_changes(mutate):
    p = profile()
    mutate(p)
    with pytest.raises(ValueError):
        compile_engine_geometry(recipe(), p)


def test_closed_airfoils_have_real_camber_and_tessellate_watertight():
    pytest.importorskip("cadquery")
    from make3d.cad import _mesh
    model = compile_engine_geometry(recipe(), profile())
    blade = next(p for p in model["parts"] if p["name"] == "fan_rotor")
    blade["parameters"].update(count=2, stagger_root_deg=0, stagger_tip_deg=0, sweep=0, lean=0)
    model["parts"] = [blade]
    built = build_cad(model)
    shape = built[0].shape
    assert shape.isValid() and len(shape.Solids()) == 1 and shape.Volume() > 0
    # In an untwisted unswept section, positive x centroid proves real curved
    # camber; a symmetric paddle would have centroid x=0.
    assert shape.Center().x > blade["parameters"]["root_chord"] * .025
    mesh = _mesh(built[0], .2)
    assert mesh.is_watertight
    assert mesh.volume > 0
    assert built[1].shape.Volume() == pytest.approx(shape.Volume(), rel=1e-9)


def test_kernel_casings_match_observed_bounds_and_rotor_roots_join_continuous_drum():
    pytest.importorskip("cadquery")
    model = compile_engine_geometry(recipe(), profile())
    keep = {"outer_casing", "core_rotor_drum", "compressor_rotor_1"}
    model["parts"] = [p for p in model["parts"] if p["name"] in keep]
    built = build_cad(model)
    parts = {p.name: p.shape for p in built}
    casing = parts["outer_casing"]
    b = casing.BoundingBox()
    assert [b.xmin, b.xmax, b.ymin, b.ymax, b.zmin, b.zmax] == pytest.approx(
        [-200, 200, -200, 200, 0, 800], abs=1e-5)
    assert casing.Volume() > 0
    drum = parts["core_rotor_drum"]
    blade = parts["compressor_rotor_1_000"]
    assert blade.intersect(drum).Volume() > 0
    assert drum.isValid() and len(drum.Solids()) == 1


def test_fan_has_a_thin_axial_band_and_does_not_extend_back_to_the_compressor():
    pytest.importorskip("cadquery")
    model = compile_engine_geometry(recipe(), profile())
    model["parts"] = [p for p in model["parts"] if p["name"] == "fan_rotor"]
    model["parts"][0]["parameters"]["count"] = 2
    bounds = build_cad(model)[0].shape.BoundingBox()
    assert .045 < bounds.zlen / recipe()["length_mm"] < .060
    assert bounds.zmax / recipe()["length_mm"] < .16


def test_new_airfoil_operation_enforces_span_and_finite_geometric_parameters():
    model = compile_engine_geometry(recipe(), profile())
    foil = next(p for p in model["parts"] if p["operation"] == "airfoil_blade_row")
    model["parts"] = [foil]
    for changes in ({"root_radius": 999}, {"camber_ratio": .9}, {"lean": math.inf},
                    {"root_chord": 10000}, {"count": True}):
        invalid = copy.deepcopy(model)
        invalid["parts"][0]["parameters"].update(changes)
        with pytest.raises(ValueError):
            validate_cad(invalid)
