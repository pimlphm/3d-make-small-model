"""Geometry checks for profiled silhouettes and connected cambered engine rows."""
import copy
import math

import pytest

from make3d.cad import build_cad, validate_cad
from make3d.engine_geometry import _curve, _profile_interval, compile_engine_geometry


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


def test_profile_split_omits_numerically_coincident_interpolation_sample():
    interval = _profile_interval([(0., 190.), (679.9999999999999, 150.), (900., 134.)], 0., 680.)
    assert [z for z, _ in interval] == [0., 680.]
    assert interval[-1][1] == pytest.approx(150.)


def test_observed_centers_and_counts_preserved_and_no_transparent_casings():
    model = compile_engine_geometry(recipe(), profile())
    assert validate_cad(model) == model
    parts = {p["name"]: p for p in model["parts"]}
    assert parts["compressor_rotor_1"]["position"][2] == pytest.approx(.282 * 800)
    assert parts["compressor_rotor_2"]["position"][2] == pytest.approx(.441 * 800)
    assert parts["turbine_rotor_1"]["position"][2] == pytest.approx(.74 * 800)
    for name in ("fan_rotor", "compressor_rotor_1", "compressor_rotor_2", "turbine_rotor_1"):
        assert parts[name]["parameters"]["count"] == 6
        assert parts[name]["operation"] == "profiled_blade_row"
    for name in ("outer_casing", "core_casing", "combustor_outer", "combustor_inner"):
        assert parts[name]["parameters"]["angle"] == 360
        assert parts[name]["color"][3] == 1
    outer_parts = [parts[name] for name in ("outer_casing", "outer_casing_bypass", "outer_casing_aft")]
    outlines = [part["parameters"]["profile"] for part in outer_parts]
    assert max(r for outline in outlines for r, _ in outline) == 200
    assert outlines[0][0][1] == 0
    assert outlines[-1][len(outlines[-1]) // 2 - 1] == pytest.approx([60, 800])
    for fore, aft in zip(outlines, outlines[1:]):
        fore_edge = len(fore) // 2
        assert fore[fore_edge - 1] == aft[0]
        assert fore[fore_edge] == aft[-1]
    assert {"core_casing_combustion", "core_casing_turbine"} <= parts.keys()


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
    keep = {"outer_casing", "outer_casing_bypass", "outer_casing_aft", "core_rotor_drum", "compressor_rotor_1"}
    model["parts"] = [p for p in model["parts"] if p["name"] in keep]
    built = build_cad(model)
    parts = {p.name: p.shape for p in built}
    casings = [parts[name] for name in ("outer_casing", "outer_casing_bypass", "outer_casing_aft")]
    bounds = [casing.BoundingBox() for casing in casings]
    assert min(b.xmin for b in bounds) == pytest.approx(-200, abs=1e-5)
    assert max(b.xmax for b in bounds) == pytest.approx(200, abs=1e-5)
    assert bounds[0].zmin == pytest.approx(0, abs=1e-5)
    assert bounds[-1].zmax == pytest.approx(800, abs=1e-5)
    for fore, aft, f_bounds, a_bounds in zip(casings, casings[1:], bounds, bounds[1:]):
        assert f_bounds.zmax == pytest.approx(a_bounds.zmin, abs=1e-5)
        assert fore.intersect(aft).Volume() == pytest.approx(0, abs=1e-5)
    assert all(casing.Volume() > 0 for casing in casings)
    drum = parts["core_rotor_drum"]
    blade = parts["compressor_rotor_1_000"]
    assert blade.intersect(drum).Volume() > 0
    assert drum.isValid() and len(drum.Solids()) == 1


def test_reference_guided_wide_fan_and_disk_stay_ahead_of_the_compressor():
    pytest.importorskip("cadquery")
    model = compile_engine_geometry(recipe(), profile())
    names = {"fan_rotor", "fan_disk", "compressor_rotor_1"}
    model["parts"] = [p for p in model["parts"] if p["name"] in names]
    fan = next(p for p in model["parts"] if p["name"] == "fan_rotor")
    station = fan["parameters"]
    assert station["root_chord"] / (station["tip_radius"] - station["root_radius"]) == pytest.approx(.704)
    assert station["stagger_root_deg"] < station["stagger_mid_deg"] < station["stagger_tip_deg"]
    for part in model["parts"]:
        part["parameters"]["count"] = 2
    bounds = {part.name: part.shape.BoundingBox() for part in build_cad(model)}
    for name in ("fan_rotor_000", "fan_rotor_001", "fan_disk"):
        assert 0 < bounds[name].zmin < bounds[name].zmax < bounds["compressor_rotor_1_000"].zmin


def test_unmeasured_turbofan_opens_a_bypass_ahead_of_the_core_exit():
    cq = pytest.importorskip("cadquery")
    model = compile_engine_geometry(recipe())
    names = {"inlet_lip", "outer_casing", "outer_casing_bypass", "bypass_nozzle",
             "core_cowl", "exhaust_nozzle_outer", "outlet_centerbody"}
    model["parts"] = [part for part in model["parts"] if part["name"] in names]
    shapes = {part.name: part.shape for part in build_cad(model)}
    lengths = {name: shape.BoundingBox() for name, shape in shapes.items()}
    assert lengths["inlet_lip"].zmin == pytest.approx(0)
    assert lengths["outer_casing"].xmax == pytest.approx(200)
    assert lengths["bypass_nozzle"].zmax == pytest.approx(.61 * 800)
    assert lengths["exhaust_nozzle_outer"].zmax == pytest.approx(800)
    assert lengths["outlet_centerbody"].zmax == pytest.approx(.997 * 800)
    # The bypass nozzle contains its thin outer lip and leaves an annular path
    # outside the smaller, overlapping core casing at the same axial station.
    bypass_station = .60 * 800
    assert lengths["core_cowl"].zmin < bypass_station < lengths["core_cowl"].zmax
    clear = cq.Vector(.61 * 200, 0, bypass_station)
    assert all(not shape.isInside(clear, 1e-6) for shape in shapes.values())
    # Separate casing sections touch only on a shared meridional projection.
    for fore, aft in zip(("inlet_lip", "outer_casing", "outer_casing_bypass"),
                         ("outer_casing", "outer_casing_bypass", "bypass_nozzle")):
        assert lengths[fore].zmax == pytest.approx(lengths[aft].zmin)
    assert lengths["core_cowl"].zmax == pytest.approx(lengths["exhaust_nozzle_outer"].zmin)
    assert shapes["outlet_centerbody"].distance(shapes["exhaust_nozzle_outer"]) > 0


def test_unmeasured_spinner_seats_on_the_disk_boss_and_keeps_the_fan_throat_clear():
    model = compile_engine_geometry(recipe())
    parts = {part["name"]: part for part in model["parts"]}
    disk = parts["fan_disk"]
    boss_face = disk["position"][2] - disk["parameters"]["hub_thickness"] / 2
    spinner = parts["inlet_spinner"]["parameters"]["profile"]
    shaft = parts["main_shaft"]
    fan = parts["fan_rotor"]["parameters"]
    spinner_face = max(z for _, z in spinner)
    assert boss_face - spinner_face == pytest.approx(.008 * disk["parameters"]["rim_width"])
    assert shaft["position"][2] == pytest.approx(spinner_face)
    assert shaft["parameters"]["radius"] == pytest.approx(disk["parameters"]["bore_radius"])
    assert fan["tip_radius"] < .854 * 200
    assert "fan_stator" in parts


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
