"""Drawing sign-off, dimensional limits and inspection must use the same revision."""
import json

import pytest

from make3d.engineering_drawing import drawing
from make3d.inspection import inspect_sheet


@pytest.fixture
def ring(tmp_path):
    bom = tmp_path / "bom.json"
    item = dict(name="ring", group="ring", operation="tube", volume_mm3=14137.17,
                bounds_mm=[[-20, -20, 0], [20, 20, 12]])
    bom.write_text(json.dumps(dict(units="mm", parts=[item])), encoding="utf8")
    spec = dict(name="ring", operation="tube", parameters=dict(outer_radius=20, inner_radius=5, height=12),
                position=[0, 0, 0], rotation=[0, 0, 0])
    return dict(spec=dict(name="shaft", parts=[spec]), files=dict(bom=str(bom)))


def test_single_part_review_and_section(tmp_path, ring):
    sheet, root = drawing(ring, tmp_path, node="ring")
    review = json.loads((root / "drafting.json").read_bytes())
    assert review == sheet["drafting"]
    assert sorted(sheet["dimensions_mm"]) == pytest.approx([10, 12, 40])
    assert review["projection"] == "第一角法" and review["paper"] == "A3"
    assert review["title_mm"] == [230, 10, 410, 66]
    assert len(review["checks"]) == 8 and all(c["passed"] for c in review["checks"])
    assert review["pending"] and not review["production_release"]
    assert not sheet["options"]["designer"] and not sheet["options"]["date"]
    section, other = drawing(ring, tmp_path, node="ring", section=True)
    assert root != other and section["drafting"]["section"]
    assert "A—A" in (other / "sheet.svg").read_text("utf-8")
    assert all(a["key"].startswith("S") for a in section["anchors"])


def test_deviations_apply_to_one_dimension_only(tmp_path, ring):
    plain, old = drawing(ring, tmp_path, node="ring")
    key = plain["anchors"][0]["key"]
    options = dict(deviations={key: [-.025, .015]}, designer="测试", revision="B", date="2026-12-17")
    sheet, root = drawing(ring, tmp_path, node="ring", options=options)
    assert old != root and sheet["drafting"]["toleranced"] == 1
    assert sheet["drafting"]["revision"] == "B"
    record, _ = inspect_sheet(sheet, root, {})
    first = record["features"][0]
    assert (first["lower"], first["upper"]) == (11.975, 12.015)
    assert first["drawing_limits"] and first["status"] == "待检"
    assert not any(a.get("drawing_limits") for a in record["features"][1:])
    with pytest.raises(ValueError, match="极限"):
        inspect_sheet(sheet, root, dict(action="save", version=record["version"],
                                      edits=[dict(id=1, lower=11.9)]))
    saved, _ = inspect_sheet(sheet, root, dict(action="save", version=record["version"],
                                             edits=[dict(id=1, actual=11.975)]))
    assert saved["features"][0]["status"] == "合格"
    assert inspect_sheet(plain, old, {})[0]["features"][0]["status"] == "待核定"


@pytest.mark.parametrize("pair", [[0, 0], [1, 0], [True, 2], [-13, 0], [0, 1e-7], [0, float("inf")]])
def test_invalid_limits_rejected(tmp_path, ring, pair):
    sheet, _ = drawing(ring, tmp_path, node="ring")
    key = sheet["anchors"][0]["key"]
    with pytest.raises(ValueError):
        drawing(ring, tmp_path, node="ring", options=dict(deviations={key: pair}))


def test_invalid_revision_data_rejected(tmp_path, ring):
    for opts in (dict(date="2026-02-29"), dict(deviations={"P1-000000000000": [0, .05]})):
        with pytest.raises(ValueError):
            drawing(ring, tmp_path, node="ring", options=opts)
