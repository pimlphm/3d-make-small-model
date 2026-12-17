"""Longitudinal section modes retain native CAD, inspection and revision semantics."""
import json
from xml.etree import ElementTree as ET

import ezdxf
import pytest

from make3d.drawing_views import DrawingProjector
from make3d.engineering_drawing import drawing
from make3d.inspection import inspect_sheet


@pytest.fixture
def tube(tmp_path):
    name = "long_tube"
    bom = tmp_path / "bom.json"
    bom.write_text(json.dumps({"units": "mm", "parts": [{
        "name": name, "group": name, "operation": "tube",
        "bounds_mm": [[-15, -15, 0], [15, 15, 160]], "volume_mm3": 95000
    }]}), encoding="utf-8")
    return {"files": {"bom": str(bom)}, "spec": {"name": name, "parts": [{
        "name": name, "operation": "tube", "parameters": {
            "outer_radius": 15, "inner_radius": 4, "height": 160
        }, "position": [0, 0, 0], "rotation": [0, 0, 0]
    }]}}


def test_longitudinal_sheets_preserve_mode_specific_dimensions_and_balloon_records(tmp_path, tube):
    p = DrawingProjector(tube)
    legacy, legacy_folder = drawing(tube, tmp_path, node="long_tube", section=True, projector=p)
    plain, plain_folder = drawing(tube, tmp_path, node="long_tube", projector=p)
    assert legacy["code"].endswith("-S") and not legacy.get("section_mode")
    assert legacy["section"] and not plain["section"]
    previous = {folder / "sheet.dxf": (folder / "sheet.dxf").read_bytes()
                for folder in (plain_folder, legacy_folder)}

    results = {}
    for mode, suffix, title in (("full", "F", "轴向全剖"), ("half", "H", "轴向半剖")):
        meta, folder = drawing(tube, tmp_path, node="long_tube", section_mode=mode, projector=p)
        results[mode] = meta, folder
        assert meta["section"] and meta["section_mode"] == mode
        assert meta["code"] == plain["code"] + "-" + suffix
        assert meta["drafting"]["cutting_plane"] == "A—A"
        assert meta["drafting"]["axis_mm"] == [0, 0]
        assert all(anchor["key"].startswith(suffix) for anchor in meta["anchors"])
        dxf = ezdxf.readfile(folder / "sheet.dxf")
        assert not dxf.audit().errors
        model = dxf.modelspace()
        assert [d.get_measurement() for d in model.query("DIMENSION")] == pytest.approx(meta["dimensions_mm"])
        assert len(model.query('SOLID[layer=="FRAME"]')) == 2
        assert any(title in e.dxf.text for e in model.query("TEXT"))
        assert any(line.dxf.start.y == line.dxf.end.y == 224 * meta["paper_to_model"]
                   for line in model.query('LINE[layer=="CENTER"]'))
        svg = ET.parse(folder / "sheet.svg").getroot()
        assert len(svg.findall('{*}polygon[@data-layer="FRAME"]')) == 2
        assert any(title in text.text for text in svg.findall('{*}text'))
        hatching = svg.findall('{*}polyline[@data-layer="SECTION"]')
        assert hatching
        ordinates = [float(point.split(",")[1]) for line in hatching for point in line.get("points").split()]
        if mode == "half":
            assert min(ordinates) >= 73
        else:
            assert min(ordinates) < 73 < max(ordinates)
        state, record = inspect_sheet(meta, folder, {})
        assert state["code"] == meta["code"] and state["node"] == meta["node"]
        assert (record / "balloon.svg").exists() and (record / "balloon.dxf").exists()

    full, full_folder = results["full"]
    half, half_folder = results["half"]
    assert len({plain_folder, legacy_folder, full_folder, half_folder}) == 4
    key = half["anchors"][0]["key"]
    revised, new_folder = drawing(tube, tmp_path, node="long_tube", section_mode="half",
                                  options={"revision": "B", "deviations": {key: [-.03, .02]}}, projector=p)
    assert revised["anchors"][0]["tolerance"] == [-.03,.02]
    assert new_folder not in (full_folder, half_folder)
    assert drawing(tube, tmp_path, node="long_tube", section_mode="full", projector=p) == (full, full_folder)
    assert all(path.read_bytes() == data for path,data in previous.items())


def test_full_and_half_are_available_for_the_assembly(tmp_path, tube):
    full, _ = drawing(tube, tmp_path, section_mode="full")
    half, _ = drawing(tube, tmp_path, section_mode="half")
    assert not full["instance"] and not half["instance"]
    assert full["node"] is None and half["node"] is None
    assert full["code"].endswith("-000-F") and half["code"].endswith("-000-H")
    with pytest.raises(ValueError, match="轴向全剖或轴向半剖"):
        drawing(tube, tmp_path, section_mode="invalid")


def test_angle_selection_has_stable_baseline_and_distinct_assembly_revisions(tmp_path, tube):
    class RecordingProjector(DrawingProjector):
        def project(self, *args, section_axis=0, section_angle=0, **kwargs):
            self.orientation = section_axis, section_angle
            return super().project(*args, **kwargs)

    projector = RecordingProjector(tube)
    baseline, baseline_folder = drawing(tube, tmp_path, section_mode="full", projector=projector)
    wrapped, wrapped_folder = drawing(tube, tmp_path, section_mode="full", section_angle=360, projector=projector)
    assert baseline == wrapped and baseline_folder == wrapped_folder
    assert (baseline["section_axis"], baseline["section_angle"]) == (0, 0)
    rotated, folder = drawing(tube, tmp_path, section_mode="full", section_axis=1, section_angle=45.5,
                              projector=projector)
    assert projector.orientation == (1, 45.5)
    assert rotated["code"] == baseline["code"] + "-A2-R45p5"
    assert (rotated["section_axis"], rotated["section_angle"]) == (1, 45.5)
    assert folder != baseline_folder
    assert rotated["anchors"][0]["key"] != baseline["anchors"][0]["key"]
    assert "轴 2 / 45.5°" in (folder/"sheet.svg").read_text(encoding="utf8")
    node, _ = drawing(tube, tmp_path, node="long_tube", section_mode="half",
                      section_axis=1, section_angle=90, projector=projector)
    assert projector.orientation == (0, 0)
    assert node["code"].endswith("-P0001-H")
    with pytest.raises(ValueError, match="剖切角度"):
        drawing(tube, tmp_path, section_mode="full", section_angle=361)
