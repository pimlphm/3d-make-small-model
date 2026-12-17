from pathlib import Path
import json

import pytest

ezdxf = pytest.importorskip("ezdxf")

from make3d.shaft_dxf import _outline, _sections, build_shaft_dxf


def _vertices():
    top = [(0, 1), (12.125, 1), (12.125, 5.125), (14.25, 5.125), (14.25, 1), (30.375, 1)]
    return top + [(x, -y) for x, y in reversed(top)]


@pytest.mark.parametrize("kind,units,factor", [("LINE", 4, 1), ("POLYLINE", 1, 25.4), ("LWPOLYLINE", 5, 10)])
def test_dxf_segments_vertical_and_unit_conversion(tmp_path, kind, units, factor):
    doc = ezdxf.new("R2010", units=units)
    points = [(y+10, 15-x) for x, y in _vertices()]
    model = doc.modelspace()
    if kind == "LINE":
        for p, q in zip(points, points[1:]+points[:1]):
            model.add_line(q, p)
    elif kind == "POLYLINE":
        model.add_polyline2d(points, close=True)
    else:
        model.add_lwpolyline(points, close=True)
    path = tmp_path/"part.dxf"
    doc.saveas(path)
    _, scale, edges = _outline(path.read_bytes())
    profile = _sections(edges)
    assert scale == factor
    assert profile["orientation"] == "vertical"
    assert profile["sections"][1]["start_mm"] == pytest.approx(12.125*factor)
    assert profile["sections"][1]["diameter_mm"] == pytest.approx(10.25*factor)
    assert profile["length_mm"] == pytest.approx(30.375*factor)


@pytest.mark.parametrize("kind", ["arc", "open", "duplicate", "eccentric", "extra", "unitless", "text", "sloped"])
def test_ambiguous_contours_do_not_trigger_solid_generation(tmp_path, kind):
    doc = ezdxf.new("R2010", units=0 if kind == "unitless" else 4)
    model = doc.modelspace()
    points = _vertices()
    if kind == "eccentric":
        points[2:4] = [(x, y+.1) for x, y in points[2:4]]
    if kind == "sloped":
        points[1] = (12, 1)
    obj = model.add_lwpolyline(points, close=kind != "open")
    if kind == "arc":
        obj[0] = (*points[0], 0, 0, .1)
    if kind == "duplicate":
        model.add_line(*points[:2])
    if kind == "extra":
        model.add_lwpolyline([(x+100, y) for x, y in points], close=True)
    if kind == "text":
        model.add_text("123")
    path = tmp_path/"sketch"
    doc.saveas(path)
    with pytest.raises(ValueError):
        build_shaft_dxf(path, tmp_path/"result")


def test_unscaled_dxf_export_and_exact_diameters(tmp_path):
    pytest.importorskip("cadquery")
    doc = ezdxf.new("R2010", units=5)
    doc.modelspace().add_lwpolyline(_vertices(), close=True)
    source = tmp_path/"uploaded-sketch"
    doc.saveas(source)
    result = build_shaft_dxf(source, tmp_path/"result")
    assert result["workflow"] == "rotating_machine"
    machine = result["machine"]
    assert machine["scale_status"] == "dxf-units"
    assert machine["dimensions_mm"] == {"length": 303.75, "shaft_diameter": 20,
                                       "outer_diameter": 102.5, "port_diameter": None}
    assert machine["stations"][1]["start_mm"] == 121.25
    assert machine["geometry_verification"]["solids_verified"] == 2
    assert Path(result["files"]["profile_overlay"]).is_file()
    solids = sum(c["count"] for c in machine["components"])
    assert solids > 2
    assert json.loads(Path(result["files"]["report"]).read_text(encoding="utf-8"))["step_roundtrip_solids"] == solids
    assert [p["station_mm"] for p in machine["load_paths"]] == pytest.approx([60.625, 223.125])
    assert all(p["connected"] for p in machine["load_paths"])
    rotor = build_shaft_dxf(source, tmp_path/"bare", bare_shaft=True)
    assert len(rotor["spec"]["parts"]) == 2
    assert rotor["spec"]["parts"] == result["spec"]["parts"][:2]


def test_mounts_follow_actual_end_shoulders_instead_of_base_diameter(tmp_path):
    pytest.importorskip("cadquery")
    doc = ezdxf.new("R2010", units=4)
    top = [(0, 12), (40, 12), (40, 10), (90, 10), (90, 60), (110, 60),
           (110, 10), (165, 10), (165, 13), (210, 13)]
    doc.modelspace().add_lwpolyline(top+[(x, -r) for x, r in reversed(top)], close=True)
    source = tmp_path/"shaft.dxf"
    doc.saveas(source)
    result = build_shaft_dxf(source, tmp_path/"out")
    routes = result["machine"]["load_paths"]
    assert len(routes) == 2 and all(p["connected"] for p in routes)
    for path, shoulder in zip(routes, ("shaft_step_01", "shaft_step_02")):
        assert path["groups"][:2] == ["main_shaft", shoulder]
        assert path["links"][1]["area_mm2"] > 0


def test_tiny_end_does_not_invent_an_overhanging_support(tmp_path):
    pytest.importorskip("cadquery")
    doc = ezdxf.new("R2010", units=4)
    top = [(0, 10), (.1, 10), (.1, 50), (40, 50), (40, 10), (200, 10)]
    doc.modelspace().add_lwpolyline(top+[(x, -r) for x, r in reversed(top)], close=True)
    source = tmp_path/"short.dxf"
    doc.saveas(source)
    result = build_shaft_dxf(source, tmp_path/"out")
    assert len(result["spec"]["parts"]) == 2
    assert not result["machine"].get("load_paths")
    assert "轴承站位待核" in result["machine"]["assumptions"][-1]
