"""Balloon layout, pinning and native CAD round trips for workshop inspection."""
from itertools import combinations
import math
from xml.etree import ElementTree as ET

import ezdxf
import pytest

from make3d.balloon_sheet import place_balloons, render_balloons
from make3d.drawing_sheet import Sheet, _width
from make3d.engineering_drawing import _titleblock


def _sheet(path, scale=2):
    s = Sheet(scale)
    fields = dict(title="检查 & 图", material="待核定", notes=["去毛刺", "检查跳动", "复测轴径", "核定公差"])
    _titleblock(s, fields, {}, "A3-1", False, "shaft", 1, "shaft-1")
    s.box(72, 180, 155, 211, "OUTLINE")
    s.circle(104, 195, 6, "OUTLINE")
    s.dim((72,211), (155,211), 220)
    s.dim((72,180), (72,211), 62, vertical=True, diameter=True)
    s.dim((72,180), (74,180), 170)
    sheet = dict(s.save(path), options=fields, code="A3-1")
    items = [dict(id=i, kind="dimension", ax=a["x"], ay=a["y"], nominal=v, status=status, x=None, y=None)
             for i, (a,v,status) in enumerate(zip(sheet["anchors"], sheet["dimensions_mm"],
                                                   ("待检", "合格", "不合格")), 1)]
    items += [dict(id=4+i, kind="note", ax=26+3.65*_width(note), ay=251.2+i*9.8,
                   nominal=None, status="待核定" if i else "待复核", x=None, y=None)
              for i, note in enumerate(fields["notes"])]
    return sheet, items


@pytest.mark.parametrize("scale", [.25, 5])
def test_balloon_export_round_trip(tmp_path, scale):
    sheet, items = _sheet(tmp_path, scale)
    original = {p:p.read_bytes() for p in tmp_path.glob("sheet.*")}
    items[2].update(x=111.75, y=141.5)
    output = tmp_path / "inspection"
    render_balloons(sheet, items, tmp_path, output)
    placed = place_balloons(sheet, items, tmp_path)
    assert placed[2] == items[2] and items[0]["x"] is None
    assert all(p.read_bytes()==data for p,data in original.items())
    doc = ezdxf.readfile(output/"balloon.dxf")
    assert not doc.audit().errors
    model = doc.modelspace()
    assert [dim.get_measurement() for dim in model.query("DIMENSION")] == pytest.approx(sheet["dimensions_mm"])
    circles = model.query('CIRCLE[layer=="BALLOON"]')
    leaders = model.query('LINE[layer=="BALLOON_LEADER"]')
    identifiers = model.query('TEXT[layer=="BALLOON_ID"]')
    root = ET.parse(output/"balloon.svg").getroot()
    groups = root.findall(".//*[@data-balloon]")
    assert len(circles)==len(leaders)==len(identifiers)==len(groups)==len(items)
    assert len(set(c.dxf.true_color for c in circles))==5
    for item, circle, line, text, group in zip(placed, circles, leaders, identifiers, groups):
        assert group.get("data-balloon")==text.dxf.text==str(item["id"])==group.find("{*}text").text
        svg = group.find("{*}circle")
        assert int(svg.get("stroke")[1:], 16)==circle.dxf.true_color
        assert (float(svg.get("cx")),float(svg.get("cy"))) == (item["x"],item["y"])
        assert tuple(circle.dxf.center) == pytest.approx((item["x"]*scale,(297-item["y"])*scale,0))
        assert text.dxf.align_point.isclose(circle.dxf.center)
        assert circle.dxf.radius==pytest.approx(scale*float(svg.get("r")))
        assert circle.dxf.center.distance(line.dxf.end)==pytest.approx(circle.dxf.radius)
        assert line.dxf.end.distance(line.dxf.start)>0


def test_pinned_priority_and_page_limits(tmp_path):
    sheet, items = _sheet(tmp_path)
    initial = place_balloons(sheet, items, tmp_path)
    items[-1].update(x=initial[0]["x"], y=initial[0]["y"])
    items[1].update(x=-500, y=900)
    items[2].update(x=math.nan, y=101)
    result = place_balloons(sheet, items, tmp_path)
    assert result[-1] == items[-1]
    assert all(4<=i["x"]<=416 and 4<=i["y"]<=293 for i in result)
    for a,b in combinations(result,2):
        assert math.hypot(a["x"]-b["x"], a["y"]-b["y"]) > 7.3
    assert result == place_balloons(sheet, result, tmp_path)


def test_four_full_width_notes_fit_the_gutter(tmp_path):
    s = Sheet(1)
    fields = dict(title="检查", material="待核定", notes=["测"*66]*4)
    _titleblock(s, fields, {}, "A3-1", False, "shaft", 1, "shaft-1")
    sheet = s.save(tmp_path)
    items = [dict(id=i+1, kind="note", ax=237, ay=251.2+i*9.8, status="待核定") for i in range(4)]
    placed = place_balloons(sheet, items, tmp_path)
    for item in placed:
        assert 237+3.65 < item["x"] < 245-3.65
        assert abs(item["y"]-item["ay"]) < 4
        assert math.hypot(item["x"]-item["ax"],item["y"]-item["ay"]) > 4.85


def test_reset_custom_mark_at_right_edge(tmp_path):
    sheet, items = _sheet(tmp_path)
    items.append(dict(id=8, kind="manual", ax=408, ay=92, x=None, y=None, status="待复核"))
    marker = place_balloons(sheet, items, tmp_path)[-1]
    assert 380 < marker["x"] < 407 and 65 < marker["y"] < 120
