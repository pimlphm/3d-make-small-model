import json
import re

import pytest

from make3d.fleet_catalog import index_html


def _data(page):
    return json.loads(re.search(r'<script type="application/json" id="catalog-data">(.*?)</script>', page).group(1))


def _part(**overrides):
    row = dict(
        code="24-001", node="main_shaft", group="shaft", title="主轴", qty=1, count=0,
        svg="parts/24-001/24-001.svg", qc_svg="parts/24-001/24-001-QC.svg",
        dxf="parts/24-001/24-001.dxf", qc_dxf="parts/24-001/24-001-QC.dxf",
        xlsx="parts/24-001/24-001.xlsx", step="parts/24-001/24-001.step",
        review="parts/24-001/24-001-review.json", revision="old-export", version=2,
    )
    row.update(overrides)
    return row


def test_legacy_pack_keeps_document_links_and_missing_classification():
    part = _part()
    page = index_html([part])
    data = _data(page)
    row, = data["parts"]
    assert row["title"] == "主轴"
    assert row["node"] == "main_shaft"
    assert row["module"] == row["machine"] == row["part_no"] == ""
    assert row["count"] == 0 and not row["blade"]
    assert row["links"] == {key: part[key] for key in ("svg", "qc_svg", "dxf", "qc_dxf", "xlsx", "step", "review")}
    assert dict(data["packages"][0]["links"])["Inspection.xlsx"] == "检验汇总表"
    assert "<strong>1</strong>实体零件" in page
    assert "<strong>1</strong>零件族" in page
    assert "<strong>0</strong>总成" in page
    assert 'id="original"' in page and 'id="balloon"' in page


def test_fleet_scopes_equal_entity_ids_and_deduplicates_in_each_pack():
    first = _part(module="低压涡轮", group="turbine_shaft", part_no="TS-100")
    second = _part(module="低压涡轮", group="turbine_shaft", part_no="TS-100")
    another = _part(code="24-002", node="tail_shaft", module="附件总成", group="shaft", part_no="TS-101")
    page = index_html([
        {"machine": "双转子甲型", "folder": "甲 型", "parts": [first, first, another]},
        {"machine": "双转子乙型", "folder": "乙型\\备份", "parts": [second]},
    ])
    data = _data(page)
    assert len(data["parts"]) == 3
    assert len({part["id"] for part in data["parts"]}) == 3
    assert [part["machine"] for part in data["parts"]] == ["双转子甲型", "双转子甲型", "双转子乙型"]
    assert data["parts"][0]["links"]["svg"] == "%E7%94%B2%20%E5%9E%8B/parts/24-001/24-001.svg"
    assert data["parts"][2]["links"]["svg"] == "%E4%B9%99%E5%9E%8B/%E5%A4%87%E4%BB%BD/parts/24-001/24-001.svg"
    assert data["parts"][2]["part_no"] == "TS-100"
    assert data["packages"][1]["links"][0][0] == "%E4%B9%99%E5%9E%8B/%E5%A4%87%E4%BB%BD/BOM.csv"
    assert "<strong>3</strong>实体零件" in page
    assert "<strong>2</strong>零件族" in page
    assert "<strong>2</strong>总成" in page


def test_real_instance_count_does_not_sum_bom_quantities_or_design_numbers():
    rows = [
        _part(code=f"C{i:04d}", node=f"rotor_blade_{i:04d}", group="rotor_blades",
              module="风扇", title=f"风扇动叶 {i}", qty=50, part_no="FAN-LEAF-A")
        for i in range(2035)
    ]
    rows += [_part(code="S1", node="disc_1", group="fan_disk", module="风扇")]
    page = index_html(rows)
    data = _data(page)
    assert len(data["parts"]) == 2036
    assert len({row["id"] for row in data["parts"]}) == 2036
    assert "<strong>2,036</strong>实体零件" in page
    assert "<strong>2</strong>零件族" in page
    assert "<strong>1</strong>总成" in page
    assert data["parts"][0]["blade"]
    assert not data["parts"][-1]["blade"]
    assert 'value="other">非叶片' in page


def test_airfoils_are_separated_from_blade_mounting_hardware():
    html = index_html([
        _part(code="B1", node="turbine_vane_01", title="涡轮静叶", group="stator_vanes"),
        _part(code="B2", node="blade_lock_ring", title="叶片锁紧环", group="blade_lock_ring"),
        _part(code="B3", node="component_03", title="叶片压板", group="plate"),
        _part(code="B4", node="component_04", title="压气机导叶", group="stage_v"),
        _part(code="B5", node="component_05", title="翼型试片", group="coupon", blade=True),
    ])
    assert [part["blade"] for part in _data(html)["parts"]] == [True, False, False, True, True]


def test_script_data_and_offline_links_do_not_interpret_markup_or_external_urls():
    title = '</script><script src="https://invalid.example/">x</script>&'
    html = index_html([_part(title=title, svg="../outside.svg", qc_svg="javascript:alert(1)",
                             dxf="//host/share/file.dxf", qc_dxf=r"C:\drawing.dxf",
                             step="零件/带 # 与 ? 的文件.step", xlsx="parts/report%raw.xlsx")])
    part, = _data(html)["parts"]
    assert part["title"] == title
    assert title not in html
    assert part["links"] == {
        "step": "%E9%9B%B6%E4%BB%B6/%E5%B8%A6%20%23%20%E4%B8%8E%20%3F%20%E7%9A%84%E6%96%87%E4%BB%B6.step",
        "xlsx": "parts/report%25raw.xlsx", "review": "parts/24-001/24-001-review.json",
    }
    with pytest.raises(ValueError, match="相对路径"):
        index_html([{"folder": "../别处", "parts": [_part()]}])


def test_empty_and_partial_indexes_are_supported():
    page = index_html([])
    assert _data(page) == {"parts": [], "packages": []}
    assert "<strong>0</strong>实体零件" in page
    page = index_html([{"code": "PART-A"}, {"node": "instance-B"}])
    assert [row["title"] for row in _data(page)["parts"]] == ["PART-A", "instance-B"]
    with pytest.raises(ValueError, match="实体标识"):
        index_html([{"title": "不完整记录"}])
