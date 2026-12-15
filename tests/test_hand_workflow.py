import json
import math
from pathlib import Path

import pytest
from PIL import Image

from make3d.hand_workflow import _export, rebuild_hand_profile
from make3d.profile_geometry import extrude_profile, loop_bounds, validate_profile


def traced_flange():
    return {
        "width_px": 100, "height_px": 70, "fit": {"rms_px": .5},
        "outer": [
            {"kind": "line", "start": [10, 10], "end": [60, 10]},
            {"kind": "arc", "start": [60, 10], "mid": [80, 30], "end": [60, 50]},
            {"kind": "line", "start": [60, 50], "end": [10, 50]},
            {"kind": "line", "start": [10, 50], "end": [10, 10]},
        ],
        "holes": [[{"kind": "circle", "center": [30, 30], "radius": 6}]],
    }


def test_profile_round_trips_native_primitives_and_rebuilds_at_new_dimensions(tmp_path):
    cq = pytest.importorskip("cadquery")
    ezdxf = pytest.importorskip("ezdxf")
    source = tmp_path / "source.png"
    Image.new("RGB", (100, 70), "white").save(source)
    first = tmp_path / "original"
    first.mkdir()
    result = _export(source, {"original_sha256": "original"}, traced_flange(), first, progress=lambda _: None)
    assert result["hand_profile"]["measurements"]["scale_basis"] == "concept_default"
    assert len(result["hand_profile"]["constraints"]) >= 6
    edited = tmp_path / "next"
    edited.mkdir()
    rebuilt = rebuild_hand_profile(first, edited, width_mm=140, thickness_mm=12)
    assert rebuilt["parent_job"] == "original"
    assert rebuilt["hand_profile"]["measurements"] == {
        "width_mm": 140.0, "height_mm": 80.0, "thickness_mm": 12.0,
        "scale_mm_per_px": 2.0, "scale_basis": "user_entered", "thickness_basis": "user_entered",
    }
    for artifact, width, depth in [(result, 100, 8), (rebuilt, 140, 12)]:
        dxf = ezdxf.readfile(artifact["files"]["profile_dxf"])
        assert dxf.units == ezdxf.units.MM
        assert [item.dxftype() for item in dxf.modelspace()] == ["LINE", "ARC", "LINE", "LINE", "CIRCLE"]
        solid, = cq.importers.importStep(artifact["files"]["step"]).solids().vals()
        bounds = solid.BoundingBox()
        factor = width / 70
        assert bounds.xlen == pytest.approx(width)
        assert bounds.zlen == pytest.approx(depth)
        assert solid.Volume() == pytest.approx((50 * 40 + math.pi * (20**2 / 2 - 6**2)) * factor**2 * depth)
        assert not solid.isInside((20 * factor, 20 * factor, depth / 2))
        assert json.loads(Path(artifact["files"]["profile_json"]).read_bytes())["profile"]["holes"]
    assert Path(result["files"]["profile_input"]).read_bytes() == Path(rebuilt["files"]["profile_input"]).read_bytes()


def test_profile_validation_rejects_nonjoining_and_outside_holes():
    pytest.importorskip("cadquery")
    trace = traced_flange()
    assert loop_bounds(trace["outer"]) == (10, 10, 80, 50)
    outside = [[{"kind": "circle", "center": [13, 30], "radius": 5}]]
    with pytest.raises(ValueError, match="内孔必须"):
        extrude_profile(*validate_profile(trace["outer"], outside), 8)
    trace["outer"][2]["start"] = [61, 50]
    with pytest.raises(ValueError, match="端点未闭合"):
        validate_profile(trace["outer"], trace["holes"])
