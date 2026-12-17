"""Geometry and independent STEP evidence for optimized preview/export paths."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest
import trimesh

cq = pytest.importorskip("cadquery")
from make3d import cad


def _part(name, operation, parameters, **placement):
    return dict(name=name, operation=operation, parameters=parameters, position=[0., 0., 0.],
                rotation=[0., 0., 0.], color=[.6, .7, .8, 1.]) | placement


def _model(*parts):
    return dict(name="preview", units="mm", assumptions=[], parts=list(parts))


def _load(path):
    return json.loads(Path(path).read_bytes())


def test_uncut_rings_have_same_dimensions_and_individual_step_coordinates(tmp_path):
    model = _model(
        _part("shaft", "cylinder", dict(radius=12., height=130.), position=[20., -4., -45.]),
        _part("sleeve", "tube", dict(inner_radius=12., outer_radius=22., height=31.),
              position=[20., -4., 45.]),
        _part("thin", "tube", dict(inner_radius=44., outer_radius=55., height=2.2),
              position=[0., 0., 35.]),
    )
    files = cad.export_cad(model, tmp_path, part_steps=True)
    rows = _load(files["bom"])["parts"]
    scene = trimesh.load(files["glb"], force="scene")
    assert len(scene.geometry) == len(rows) == 3
    assert _load(files["report"])["step_roundtrip_solids"] == 3
    with ZipFile(files["parts_zip"]) as z:
        index = json.loads(z.read("index.json"))
        assert index["coordinates"] == "assembly" and index["units"] == "mm"
        for item, row in zip(index["parts"], rows, strict=True):
            assert item["name"] == row["name"]
            data = z.read(item["path"])
            assert hashlib.sha256(data).hexdigest() == item["sha256"]
            path = tmp_path / (item["name"] + ".step")
            path.write_bytes(data)
            solid, = cq.importers.importStep(str(path)).solids().vals()
            box = solid.BoundingBox()
            assert solid.isValid() and solid.Volume() == pytest.approx(row["volume_mm3"], rel=1e-7)
            np.testing.assert_allclose([[box.xmin, box.ymin, box.zmin], [box.xmax, box.ymax, box.zmax]],
                                       row["bounds_mm"], atol=2e-5)
            mesh = scene.geometry[item["name"]]
            assert row["preview_deflection_mode"] == "analytic_mm"
            assert mesh.is_watertight and mesh.is_volume
            np.testing.assert_allclose(mesh.bounds*1000, row["bounds_mm"], atol=2e-5)
            assert mesh.volume*1e9 == pytest.approx(solid.Volume(), rel=.001)
    assert not list(tmp_path.rglob("part-writing.step"))


def test_rotated_and_cut_cylinders_use_actual_brep(tmp_path):
    model = _model(
        _part("cross", "cylinder", dict(radius=4., height=16.), rotation=[90., 0., 0.]),
        _part("drilled", "tube", dict(inner_radius=5., outer_radius=30., height=8.), cuts=[
            dict(operation="cylinder", parameters=dict(radius=4., height=10.),
                 position=[17., 0., -1.], rotation=[0., 0., 0.])]))
    files = cad.export_cad(model, tmp_path)
    rows = _load(files["bom"])["parts"]
    assert all(row["preview_deflection_mode"] == "relative" for row in rows)
    scene = trimesh.load(files["glb"], force="scene")
    for row in rows:
        assert scene.geometry[row["name"]].volume*1e9 == pytest.approx(row["volume_mm3"], rel=.002)


def test_radial_pattern_reuses_only_a_single_unskewed_mesh(tmp_path):
    p = dict(count=7, root_radius=40., tip_radius=150.,
             centerline_deg=[0., 2., 6., 11., 16., 22., 28.],
             sector_width_deg=[18., 20., 22., 25., 27., 30., 32.])
    row = _part("vane", "radial_blade_row", p, position=[13., -20., 18.], rotation=[0., 0., 5.])
    files = cad.export_cad(_model(row), tmp_path, part_steps=True)
    rows = _load(files["bom"])["parts"]
    assert [entry["preview_rotated_instance"] for entry in rows] == [False] + [True]*6
    assert _load(files["report"])["individual_step_count"] == 7
    scene = trimesh.load(files["glb"], force="scene")
    volumes = []
    for item in rows:
        mesh = scene.geometry[item["name"]]
        assert mesh.is_watertight
        assert item["preview_deflection_mode"] == "absolute_mm"
        volumes.append(mesh.volume)
        np.testing.assert_allclose(mesh.bounds*1000, item["bounds_mm"], atol=.2)
    np.testing.assert_allclose(volumes, volumes[0], rtol=1e-5)
    row["rotation"] = [8., 0., 5.]
    first = cad.build_cad(_model(row))[0]
    masters = {}
    _, _, reused = cad._row_preview(first, row, .1, masters)
    assert not reused and not masters
