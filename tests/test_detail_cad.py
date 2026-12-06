"""Real closed geometry for bounded engine pipe routes and flange fastener rows."""
import copy
import json
import math
from pathlib import Path

import pytest

pytest.importorskip("cadquery")

from make3d.cad import _mesh, build_cad, export_cad, validate_cad


def part(operation, parameters, name="detail", **kwargs):
    return {"name": name, "operation": operation, "parameters": parameters,
            "position": [0, 0, 0], "rotation": [0, 0, 0],
            "color": [.45, .5, .55, 1], **kwargs}


def spec(*parts):
    return {"name": "detail_model", "units": "mm", "assumptions": ["Concept routes and fasteners."],
            "parts": list(parts)}


def test_curved_pipe_is_one_continuous_positive_closed_solid_and_mesh():
    # This route bends in all three coordinates and is one smooth sweep,
    # rather than touching independent straight cylinders.
    path = [[0, 0, 0], [25, 0, 0], [45, 15, 5], [60, 30, 15], [85, 30, 15]]
    built = build_cad(spec(part("pipe", {"path": path, "radius": 2})))[0]
    shape = built.shape
    assert shape.isValid() and len(shape.Solids()) == 1
    assert all(shell.Closed() for shell in shape.Shells())
    assert shape.Volume() > math.pi * 4 * math.dist(path[0], path[-1])
    bounds = shape.BoundingBox()
    assert bounds.xmin < 1 and bounds.xmax > 84
    assert bounds.ymin < -1 and bounds.ymax > 31
    assert bounds.zmin < -1 and bounds.zmax > 16
    # Each interpolation station lies inside/on the swept solid. A disjoint
    # segment assembly or wrong sweep orientation fails this continuity check.
    import cadquery as cq
    assert all(shape.isInside(cq.Vector(*point), 1e-5) for point in path)
    mesh = _mesh(built, .15)
    assert mesh.is_watertight and mesh.volume > 0


def test_two_point_pipe_respects_plane_and_world_transform_with_analytical_volume():
    model = spec(part("pipe", {"path": [[0, 0, 0], [40, 0, 0]], "radius": 2},
                      rotation=[0, 0, 90], position=[100, 200, 300]))
    built = build_cad(model)[0].shape
    assert built.Volume() == pytest.approx(math.pi * 4 * 40, rel=1e-8)
    bounds = built.BoundingBox()
    assert [bounds.xmin, bounds.xmax, bounds.ymin, bounds.ymax, bounds.zmin, bounds.zmax] == pytest.approx(
        [98, 102, 200, 240, 298, 302], abs=1e-5)


def test_cylinder_row_has_named_valid_fasteners_at_true_orbit_centres():
    model = spec(part("cylinder_row", {"radius": 2, "height": 6, "orbit_radius": 40, "count": 8},
                      name="flange_bolts", rotation=[90, 0, 0], position=[100, 200, 300]))
    built = build_cad(model)
    assert [p.name for p in built] == [f"flange_bolts_{index:03d}" for index in range(8)]
    for index, bolt in enumerate(built):
        assert bolt.group == "flange_bolts" and bolt.operation == "cylinder_row"
        assert bolt.shape.isValid() and len(bolt.shape.Solids()) == 1
        assert bolt.shape.Volume() == pytest.approx(math.pi * 4 * 6, rel=1e-8)
        angle = math.radians(index * 45)
        centre = bolt.shape.Center()
        # Pattern is applied before the world rotation: XY orbit -> XZ orbit,
        # while the local Z cylinder midpoint maps to a constant world Y.
        assert [centre.x, centre.y, centre.z] == pytest.approx(
            [100 + 40 * math.cos(angle), 197, 300 + 40 * math.sin(angle)], abs=1e-6)
    first_mesh = _mesh(built[0], .15)
    assert first_mesh.is_watertight and first_mesh.volume > 0


@pytest.mark.parametrize("parameters", [
    {"path": [[0, 0, 0]], "radius": 1},
    {"path": [[i, 0, 0] for i in range(25)], "radius": .1},
    {"path": [[0, 0, 0], [20, 0, 0], [0, 0, 0]], "radius": 1},
    {"path": [[0, 0, 0], [0, 0, 0]], "radius": 1},
    {"path": [[0, 0, 0], [math.nan, 0, 0]], "radius": 1},
    {"path": [[0, 0, 0], [20, math.inf, 0]], "radius": 1},
    {"path": [[0, 0], [20, 0]], "radius": 1},
    {"path": [[False, 0, 0], [20, 0, 0]], "radius": 1},
    {"path": [[0, 0, 0], [4, 0, 0]], "radius": 2},
])
def test_invalid_or_unbounded_pipe_data_is_rejected_before_kernel(parameters):
    with pytest.raises(ValueError):
        validate_cad(spec(part("pipe", parameters)))


@pytest.mark.parametrize("changes", [
    {"orbit_radius": 2}, {"orbit_radius": 1}, {"radius": math.nan},
    {"height": math.inf}, {"count": 1}, {"count": 121}, {"count": True}, {"count": 4.0},
])
def test_invalid_cylinder_row_parameters_are_rejected_before_kernel(changes):
    parameters = {"radius": 2, "height": 6, "orbit_radius": 40, "count": 8}
    parameters.update(changes)
    with pytest.raises(ValueError):
        validate_cad(spec(part("cylinder_row", parameters)))


def test_cylinder_row_expanded_budget_and_name_collision_are_enforced():
    row = part("cylinder_row", {"radius": 2, "height": 6, "orbit_radius": 40, "count": 120})
    rows = [copy.deepcopy(row) for _ in range(11)]
    for index, item in enumerate(rows):
        item["name"] = f"bolts_{index}"
    with pytest.raises(ValueError, match="budget"):
        validate_cad(spec(*rows))
    body = part("box", {"size": [10, 10, 10]}, name="detail_000")
    for parts in [(row, body), (body, row)]:
        with pytest.raises(ValueError, match="collide"):
            validate_cad(spec(*parts))


def test_pipe_and_flange_row_step_glb_export_preserves_actual_solids(tmp_path):
    model = spec(
        part("pipe", {"path": [[0, 0, 0], [25, 0, 0], [50, 20, 10]], "radius": 1.5}, name="upper_route"),
        part("cylinder_row", {"radius": 2, "height": 6, "orbit_radius": 40, "count": 6}, name="flange"),
    )
    files = export_cad(model, tmp_path)
    report = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
    assert report["solid_count"] == report["step_roundtrip_solids"] == report["glb_roundtrip_parts"] == 7
    assert report["all_solids_valid"] and report["all_preview_meshes_watertight"]
    assert report["step_roundtrip_verified"]
    bom = json.loads(Path(files["bom"]).read_text(encoding="utf-8"))
    assert {entry["name"] for entry in bom["parts"]} == {"upper_route", *(f"flange_{i:03d}" for i in range(6))}
