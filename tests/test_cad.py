"""Real geometry checks for the data-only CAD compiler and its exported artifacts."""
import copy
import json
import math
from pathlib import Path

import numpy as np
import pytest
import trimesh

pytest.importorskip("cadquery")

from make3d.cad import build_cad, export_cad, validate_cad


def part(operation, parameters, name="body", **kwargs):
    return {"name": name, "operation": operation, "parameters": parameters,
            "position": [0, 0, 0], "rotation": [0, 0, 0],
            "color": [.3, .5, .7, 1], **kwargs}


def spec(*parts):
    return {"name": "test_model", "units": "mm", "assumptions": ["Illustrative dimensions."],
            "parts": list(parts)}


def test_cylinder_through_holes_remove_analytical_volume():
    body = part("box", {"size": [100, 60, 10]}, cuts=[
        {"operation": "cylinder", "parameters": {"radius": 5, "height": 30},
         "position": [x, 0, -15], "rotation": [0, 0, 0]}
        for x in (-30, 0, 30)
    ])
    built = build_cad(spec(body))[0].shape
    assert built.isValid()
    assert len(built.Solids()) == 1
    assert built.Volume() == pytest.approx(100 * 60 * 10 - 3 * math.pi * 25 * 10, rel=1e-8)


def test_revolved_profile_is_true_hollow_solid_and_rotation_preserved():
    ring = part("revolve", {"profile": [[10, 0], [20, 0], [20, 30], [10, 30]], "angle": 360},
                rotation=[0, 90, 0], position=[100, 200, 300])
    shape = build_cad(spec(ring))[0].shape
    assert shape.Volume() == pytest.approx(math.pi * (400 - 100) * 30, rel=1e-8)
    b = shape.BoundingBox()
    assert [b.xmin, b.xmax, b.ymin, b.ymax, b.zmin, b.zmax] == pytest.approx(
        [100, 130, 180, 220, 280, 320], abs=1e-5)


def test_rotated_cutter_is_applied_before_world_part_transform():
    body = part("box", {"size": [100, 60, 10]}, rotation=[0, 0, 90],
                position=[200, 0, 0], cuts=[
        {"operation": "cylinder", "parameters": {"radius": 2, "height": 120},
         "position": [-60, 0, 0], "rotation": [0, 90, 0]}
    ])
    shape = build_cad(spec(body))[0].shape
    assert shape.Volume() == pytest.approx(60000 - math.pi * 4 * 100, rel=1e-8)
    bounds = shape.BoundingBox()
    assert [bounds.xmin, bounds.xmax, bounds.ymin, bounds.ymax] == pytest.approx(
        [170, 230, -50, 50], abs=1e-5)


def test_blade_row_is_patterned_twisted_closed_geometry():
    blade = part("blade_row", {"root_radius": 30, "tip_radius": 100, "chord": 25,
                               "thickness": 3, "twist_deg": 35, "sweep": 7, "count": 8})
    built = build_cad(spec(blade))
    assert [p.name for p in built] == [f"body_{i:03d}" for i in range(8)]
    volumes = [p.shape.Volume() for p in built]
    assert min(volumes) > 0
    assert np.max(volumes) == pytest.approx(np.min(volumes), rel=1e-9)
    assert all(p.shape.isValid() for p in built)
    centers = np.array([[p.shape.Center().x, p.shape.Center().y] for p in built])
    assert centers.sum(axis=0) == pytest.approx([0, 0], abs=1e-6)


def test_step_and_glb_roundtrip_preserve_solids_units_and_transform(tmp_path):
    model = spec(
        part("box", {"size": [10, 20, 30]}, name="transformed_box",
             rotation=[0, 0, 90], position=[100, 200, 300], color=[1, 0, 0, .6]),
        part("tube", {"outer_radius": 12, "inner_radius": 8, "height": 25}, name="bored_hub"),
        part("cone", {"radius_bottom": 10, "radius_top": 0, "height": 20}, name="cone_tip"),
        part("extrude", {"polygon": [[0, 0], [30, 0], [30, 5], [5, 5], [5, 30], [0, 30]],
                         "height": 4}, name="l_bracket", position=[-50, 0, 0]),
    )
    paths = export_cad(model, tmp_path)
    report = json.loads(Path(paths["report"]).read_text(encoding="utf-8"))
    assert report["solid_count"] == 4
    assert report["step_roundtrip_verified"]
    assert report["step_units"] == report["stl_units"] == "mm"
    assert report["glb_units"] == "m"
    assert not report["engineering_design_verified"]
    scene = trimesh.load(paths["glb"], force="scene")
    assert set(scene.geometry) == {p["name"] for p in model["parts"]}
    transformed = scene.geometry["transformed_box"]
    np.testing.assert_allclose(transformed.bounds, [[.09, .195, .285], [.11, .205, .315]], atol=1e-6)
    assert transformed.visual.material.alphaMode == "BLEND"
    assert transformed.visual.material.baseColorFactor[3] == 153
    step_text = Path(paths["step"]).read_text(encoding="utf-8")
    assert "transformed_box" in step_text and "bored_hub" in step_text
    assert export_cad(model, tmp_path) == paths
    # Content-addressed snapshots must not silently reuse tampered geometry.
    Path(paths["glb"]).write_bytes(b"glTFtampered")
    with pytest.raises(ValueError, match="checksum"):
        export_cad(model, tmp_path)


@pytest.mark.parametrize("mutation", [
    lambda m: m.update(units="m"),
    lambda m: m["parts"][0]["parameters"].update(outer_radius=float("nan")),
    lambda m: m["parts"][0]["parameters"].update(inner_radius=30),
    lambda m: m["parts"][0].update(operation="python"),
    lambda m: m["parts"][0].update(name="../../escape"),
    lambda m: m["parts"][0].update(position=[True, 0, 0]),
])
def test_invalid_model_rejected_before_kernel(mutation):
    model = spec(part("tube", {"outer_radius": 20, "inner_radius": 10, "height": 30}))
    mutation(model)
    with pytest.raises(ValueError):
        validate_cad(model)


def test_self_intersection_and_expansion_budget_rejected():
    with pytest.raises(ValueError, match="non-self-intersecting"):
        validate_cad(spec(part("extrude", {"polygon": [[0, 0], [30, 10], [0, 20], [20, 0]], "height": 5})))
    blade = part("blade_row", {"root_radius": 30, "tip_radius": 100, "chord": 25,
                               "thickness": 3, "twist_deg": 35, "sweep": 7, "count": 120})
    blades = [copy.deepcopy(blade) for _ in range(11)]
    for i, b in enumerate(blades):
        b["name"] = f"row_{i}"
    with pytest.raises(ValueError, match="budget"):
        validate_cad(spec(*blades))


def test_nonintersecting_or_destructive_cutter_rejected():
    model = spec(part("box", {"size": [10, 10, 10]}, cuts=[
        {"operation": "cylinder", "parameters": {"radius": 1, "height": 20},
         "position": [100, 100, 0], "rotation": [0, 0, 0]}]))
    with pytest.raises(ValueError, match="did not remove"):
        build_cad(model)
    model["parts"][0]["cuts"][0]["parameters"].update(radius=100)
    model["parts"][0]["cuts"][0]["position"] = [0, 0, -10]
    with pytest.raises(ValueError, match="valid positive-volume"):
        build_cad(model)


def test_authored_engine_example_is_labelled_and_within_budgets():
    path = Path(__file__).resolve().parents[1] / "examples" / "turbofan-concept.json"
    engine = validate_cad(json.loads(path.read_text(encoding="utf-8")))
    assert len(engine["parts"]) >= 30
    assert "example recipe, not an image-generated result" in " ".join(engine["assumptions"])
