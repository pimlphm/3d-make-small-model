"""A3 plot settings and dimension graphics must survive a CAD round trip."""
import json
import math
import re
from xml.etree import ElementTree as ET

import ezdxf
import pytest
import trimesh
from ezdxf.lldxf.const import VSF_LOCK_ZOOM

from make3d.drafting_iso import draw_iso
from make3d.drawing_sheet import LAYERS, PAPER_MM, VIEWPORT_LAYER, Sheet, _factor
from make3d.drawing_views import DrawingProjector


@pytest.mark.parametrize(("minimum", "expected"), [
    (0.07, 0.1), (0.1, 0.1), (0.11, 0.2), (0.21, 0.5), (0.51, 1),
    (1, 1), (1.01, 2), (2, 2), (2.01, 5), (5.01, 10), (11, 20),
])
def test_gb_preferred_scale_series(minimum, expected):
    assert _factor(minimum) == expected


@pytest.mark.parametrize("factor", [0.2, 1, 5])
def test_a3_layout_and_model_scale(tmp_path, factor):
    sheet = Sheet(factor)
    sheet.box(25, 5, 415, 292)
    sheet.line(30, 10, 80, 10, "OUTLINE")
    sheet.line(30, 20, 80, 20, "HIDDEN")
    sheet.line(30, 30, 80, 30, "CENTER")
    sheet.line(30, 40, 80, 40, "TABLE")
    sheet.save(tmp_path)

    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    assert doc.units == 4 and not doc.audit().errors
    assert doc.header["$TILEMODE"] == 0
    assert doc.header["$PSLTSCALE"] == 0
    paper = doc.layouts.active_layout()
    assert paper.name == "A3"
    assert (paper.dxf.paper_width, paper.dxf.paper_height) == PAPER_MM
    assert paper.dxf.plot_paper_units == 1 and paper.dxf.plot_rotation == 0
    assert paper.dxf.plot_type == 5 and paper.get_plot_unit_scale_factor() == 1
    assert paper.dxf.standard_scale_type == 16
    assert paper.dxf.current_style_sheet == "monochrome.ctb"
    assert paper.dxf.plot_layout_flags & paper.PRINT_LINEWEIGHTS
    assert not paper.dxf.plot_layout_flags & paper.PLOT_VIEWPORT_BORDERS
    viewport, = (vp for vp in paper.viewports() if vp is not paper.main_viewport())
    assert viewport.dxf.flags & VSF_LOCK_ZOOM
    assert viewport.dxf.layer == VIEWPORT_LAYER
    assert doc.layers.get(VIEWPORT_LAYER).dxf.plot == 0
    assert doc.layers.get(VIEWPORT_LAYER).is_off()

    line, = doc.modelspace().query('LINE[layer=="OUTLINE"]')
    assert line.dxf.start.distance(line.dxf.end) == pytest.approx(50 * factor)
    transform = viewport.get_transformation_matrix()
    assert tuple(transform.transform(line.dxf.start)) == pytest.approx((30, 10, 0))
    assert tuple(transform.transform(line.dxf.end)) == pytest.approx((80, 10, 0))
    assert tuple(viewport.dxf.center) == (210, 148.5, 0)
    assert viewport.dxf.height / viewport.dxf.view_height == pytest.approx(1 / factor)

    root = ET.parse(tmp_path / "sheet.svg").getroot()
    assert (root.get("width"), root.get("height")) == ("420mm", "297mm")
    assert root.get("viewBox") == "0 0 420 297"
    for path in root.findall("{*}polyline"):
        layer = path.get("data-layer")
        assert doc.layers.get(layer).dxf.color == 7
        expected = .50 if layer in {"FRAME", "OUTLINE"} else .25
        assert float(path.get("stroke-width")) == expected
        assert doc.layers.get(layer).dxf.lineweight == 100 * expected
    assert root.find('{*}polyline[@data-layer="HIDDEN"]').get("stroke-dasharray") == "2.5 1"
    assert root.find('{*}polyline[@data-layer="CENTER"]').get("stroke-dasharray") == "10 1 1 1"


def test_dimension_block_and_tolerance_round_trip(tmp_path):
    factor = 2
    sheet = Sheet(factor)
    sheet.dim((70, 40), (110, 40), 50)
    sheet.dim((70, 40), (70, 90), 60, vertical=True, diameter=True)
    sheet.dim((110, 40), (111, 40), 30, tolerance=(-.020, .035))
    sheet.dim((70, 40), (70, 90), 115, vertical=True, tolerance=(.01, .03))
    sheet.dim((70, 40), (110, 40), 60, tolerance=(-.04, .04))
    sheet.dim((70, 40), (110, 40), 70, tolerance=(-.025, -.010))
    sheet.dim((70, 40), (110, 40), 80, tolerance=(-.000001, .000002))
    metadata = sheet.save(tmp_path)

    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    assert not doc.audit().errors
    dims = doc.modelspace().query("DIMENSION")
    assert [d.get_measurement() for d in dims] == pytest.approx([80, 100, 2, 100, 80, 80, 80])
    assert [d.get_measurement() for d in dims] == pytest.approx(metadata["dimensions_mm"])
    for dim, (lower, upper) in zip(dims[2:], [
        (-.02, .035), (.01, .03), (-.04, .04), (-.025, -.010), (-.000001, .000002)
    ]):
        override = dim.override()
        assert override.get("dimtol") == 1
        assert override.get("dimtp") == upper
        assert override.get("dimtm") == -lower

    root = ET.parse(tmp_path / "sheet.svg").getroot()
    labels = root.findall('{*}text[@data-layer="DIM"]')
    assert [label.text for label in labels] == ["80", "Ø100", "2", "100", "80", "80", "80"]
    assert [label.text for label in root.findall('{*}text[@data-layer="DIM_TOL"]')] == [
        "+0.035", "-0.02", "+0.03", "+0.01", "±0.04", "-0.01", "-0.025", "+0.000002", "-0.000001"
    ]
    native_lines = []
    native_polygons = []
    for dim, label, anchor in zip(dims, labels, metadata["anchors"]):
        assert (float(label.get("x")), float(label.get("y"))) == (anchor["x"], anchor["y"])
        assert label.get("fill") == LAYERS["DIM"][3]
        native_text, = (e for e in dim.virtual_entities() if e.dxftype() == "MTEXT")
        assert native_text.dxf.char_height / factor == float(label.get("font-size"))
        if dim is dims[0] or dim is dims[1]:
            assert (anchor["x"], anchor["y"]) == pytest.approx((
                native_text.dxf.insert.x / factor, PAPER_MM[1] - native_text.dxf.insert.y / factor
            ))
        for entity in dim.virtual_entities():
            if entity.dxftype() == "LINE":
                native_lines.append([
                    (p.x / factor, PAPER_MM[1] - p.y / factor)
                    for p in (entity.dxf.start, entity.dxf.end)
                ])
            elif entity.dxftype() == "INSERT":
                arrow, = entity.virtual_entities()
                native_polygons.append([
                    (p.x / factor, PAPER_MM[1] - p.y / factor) for p in arrow.vertices()
                ])
    assert metadata["anchors"][0]["y"] < PAPER_MM[1] - 50
    assert metadata["anchors"][1]["x"] < 60
    assert labels[1].get("transform").startswith("rotate(-90 ")
    svg_polygons = root.findall('{*}polygon[@data-layer="DIM"]')
    assert len(svg_polygons) == len(native_polygons) == 2 * len(dims)
    svg_lines = root.findall('{*}polyline[@data-layer="DIM"]')
    assert len(svg_lines) == len(native_lines)
    for path, expected in zip([*svg_lines, *svg_polygons], [*native_lines, *native_polygons]):
        points = path.get("points").split()
        assert len(points) == len(expected)
        for point, expected_point in zip(points, expected):
            assert tuple(map(float, point.split(","))) == pytest.approx(expected_point, abs=5.1e-5)


def test_end_view_cross_intersects_at_long_strokes(tmp_path):
    sheet = Sheet(2)
    sheet.view({"bounds": [-20, -20, 20, 20], "circles": [(0, 0, 20)]},
               lambda u, v: (300 + u, 200 + v), (0, 0))
    sheet.save(tmp_path)
    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    lines = doc.modelspace().query('LINE[layer=="CENTER"]')
    svg = ET.parse(tmp_path / "sheet.svg").getroot()
    paths = svg.findall('{*}polyline[@data-layer="CENTER"]')
    assert len(paths) == len(lines) > 2
    assert all(line.dxf.linetype == "Continuous" for line in lines)
    for path, line in zip(paths, lines):
        assert not path.get("stroke-dasharray")
        expected = [(p.x / 2, PAPER_MM[1] - p.y / 2) for p in (line.dxf.start, line.dxf.end)]
        for point, pair in zip(path.get("points").split(), expected):
            assert tuple(map(float, point.split(","))) == pytest.approx(pair, abs=5.1e-5)
    for axis, center in enumerate((300, 200)):
        intervals = sorted(tuple(sorted((line.dxf.start[axis] / 2, line.dxf.end[axis] / 2)))
                           for line in lines if line.dxf.start[axis] != line.dxf.end[axis])
        assert (intervals[0][0], intervals[-1][1]) == (center - 23, center + 23)
        assert intervals[0][1] - intervals[0][0] > 3
        assert intervals[-1][1] - intervals[-1][0] > 3
        assert (center - 5, center + 5) in intervals


@pytest.mark.parametrize(("bottom", "top", "outside_top"), [
    (222.38, 225.62, True), (277, 280.24, False)
])
def test_narrow_diameter_text_sits_outside_witness_lines(tmp_path, bottom, top, outside_top):
    sheet = Sheet(5)
    sheet.dim((329, bottom), (329, top), 358, vertical=True, diameter=True)
    metadata = sheet.save(tmp_path)
    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    dim, = doc.modelspace().query("DIMENSION")
    assert dim.get_measurement() == pytest.approx(16.2)
    assert dim.dxf.dimtype & dim.USER_LOCATION_OVERRIDE
    native, = (e for e in dim.virtual_entities() if e.dxftype() == "MTEXT")
    svg = ET.parse(tmp_path / "sheet.svg").getroot()
    text, = svg.findall('{*}text[@data-layer="DIM"]')
    assert text.text == "Ø16.2"
    x, y = float(text.get("x")), float(text.get("y"))
    assert (x, y) == (metadata["anchors"][0]["x"], metadata["anchors"][0]["y"])
    assert x == pytest.approx(native.dxf.insert.x / 5) and x < 358
    assert y == pytest.approx(PAPER_MM[1] - native.dxf.insert.y / 5)
    # Leave space for half of the rotated label plus a 3 mm gap.
    if outside_top:
        assert PAPER_MM[1] - y > top + 8
    else:
        assert PAPER_MM[1] - y < bottom - 8


@pytest.mark.parametrize("factor", [.2, .5, 1, 2, 5, 10])
@pytest.mark.parametrize("deviations", [(-.025, .015), (-.025, .025)])
def test_toleranced_dimension_print_heights_at_every_scale(tmp_path, factor, deviations):
    sheet = Sheet(factor)
    sheet.dim((110, 40), (131.8058, 40), 50, tolerance=deviations)
    sheet.dim((110, 40), (131.8058, 40), 70)
    sheet.save(tmp_path)

    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    assert not doc.audit().errors
    paper = doc.layouts.active_layout()
    viewport, = [vp for vp in paper.viewports() if vp is not paper.main_viewport()]
    plot_scale = viewport.get_scale() * paper.get_plot_unit_scale_factor()
    toleranced, plain = doc.modelspace().query("DIMENSION")
    override = toleranced.override()
    assert override.get("dimtol") == 1
    assert override.get("dimtm") == -deviations[0]
    assert override.get("dimtp") == deviations[1]
    assert override.get("dimtxt") * override.get("dimscale") * plot_scale == pytest.approx(3.5)
    assert override.get("dimtfac") == pytest.approx(2.5 / 3.5)
    assert plain.override().get("dimscale") == factor
    native, = [e for e in toleranced.virtual_entities() if e.dxftype() == "MTEXT"]
    relative_height, = re.findall(r"\\H([\d.]+)x;", native.text)
    assert native.dxf.char_height * plot_scale == pytest.approx(3.5)
    assert native.dxf.char_height * float(relative_height) * plot_scale == pytest.approx(2.5)
    assert toleranced.get_measurement() == pytest.approx(plain.get_measurement())

    root = ET.parse(tmp_path / "sheet.svg").getroot()
    for el in root.findall('{*}text[@data-layer="DIM"]'):
        assert float(el.get("font-size")) == pytest.approx(3.5)
    tolerance_labels = root.findall('{*}text[@data-layer="DIM_TOL"]')
    expected = ["+0.015", "-0.025"] if deviations[1] == .015 else ["±0.025"]
    assert [el.text for el in tolerance_labels] == expected
    assert all(float(el.get("font-size")) == pytest.approx(2.5) for el in tolerance_labels)


def test_isometric_view_is_editable_and_uses_its_own_standard_scale(tmp_path):
    mesh = trimesh.creation.box(extents=(.15, .08, .04))
    scene = trimesh.Scene()
    scene.add_geometry(mesh, node_name="sample")
    glb = tmp_path / "sample.glb"
    bom = tmp_path / "bom.json"
    bom.write_text(json.dumps({"units": "mm", "parts": [{
        "name": "sample", "group": "sample", "bounds_mm": [[-75, -40, -20], [75, 40, 20]]
    }]}), encoding="utf8")
    projector = DrawingProjector({"files": {"glb": str(glb), "bom": str(bom)}})
    sheet = Sheet(2)
    assert not draw_iso(sheet, projector, "sample")
    glb.write_bytes(scene.export(file_type="glb"))
    assert not draw_iso(sheet, projector, None)
    assert draw_iso(sheet, projector, "sample")
    sheet.save(tmp_path)

    doc = ezdxf.readfile(tmp_path / "sheet.dxf")
    assert not doc.audit().errors
    title, = doc.modelspace().query("TEXT")
    assert title.dxf.text == "轴测图（1∶5）"
    xml = ET.parse(tmp_path / "sheet.svg").getroot()
    assert xml.find('{*}text[@data-layer="TABLE"]').text == title.dxf.text
    paths = xml.findall('{*}polyline[@data-layer="OUTLINE"]')
    assert paths
    assert not xml.findall('{*}polyline[@data-layer="HIDDEN"]')
    angles = set()
    for path in paths:
        points = [tuple(map(float, point.split(","))) for point in path.get("points").split()]
        assert all(263 <= x <= 397 and 92 <= PAPER_MM[1] - y <= 153 for x, y in points)
        for (x, y), (u, v) in zip(points, points[1:]):
            angles.add(round(math.degrees(math.atan2(v - y, u - x))) % 180)
    assert angles == {30, 90, 150}
