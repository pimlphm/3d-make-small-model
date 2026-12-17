"""Pixel-driven shaft identification, geometry, and handoff to the FE pipeline."""
import json
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageOps
import pytest

from make3d.shaft_profile import build_shaft_sketch, compile_shaft_profile, trace_shaft_profile


# Axial lengths and radii in source pixels. No text or filename hints are needed.
_DISCS = [(134, 14), (49, 96), (177, 14), (58, 81), (100, 14)]
_STEPS = [(70, 16), (153, 26), (98, 40), (96, 32), (80, 16)]


def _drawing(segments=_DISCS, *, filled=False, vertical=False, angle=0):
    width = sum(w for w, _ in segments)
    page = Image.new("RGB", (width+120, 320), "white")
    pen = ImageDraw.Draw(page)
    top, x = [], 60
    for length, radius in segments:
        top += [(x, 160-radius), (x+length, 160-radius)]
        x += length
    border = top + [(x, 320-y) for x, y in reversed(top)]
    if filled:
        pen.polygon(border, fill="black")
    else:
        pen.line(border+[border[0]], width=3, fill="black", joint="curve")
        pen.line((25, 160, width+95, 160), fill="gray")
    if vertical:
        page = page.transpose(Image.Transpose.TRANSPOSE)
    if angle:
        page = page.rotate(angle, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC)
    return page


@pytest.mark.parametrize("vertical,filled,angle", [(False, False, 0), (True, True, 0), (False, False, 3)])
def test_scanned_geometry_preserves_station_order_and_scale(tmp_path, vertical, filled, angle):
    image_path = tmp_path/"sample.png"
    _drawing(vertical=vertical, filled=filled, angle=angle).save(image_path)
    profile = trace_shaft_profile(image_path)
    assert profile["orientation"] == ("vertical" if vertical else "horizontal")
    assert abs(profile["tilt_deg"]) == pytest.approx(angle, abs=.25)
    assert profile["axis_p95_error_px"] < 2
    assert profile["diameter_mean_abs_error_px"] < 1.0
    assert [s["diameter_px"] for s in profile["sections"]] == pytest.approx([2*r for _, r in _DISCS], abs=1.1)
    assert [s["end_px"] - s["start_px"] for s in profile["sections"]] == pytest.approx(
        [w for w, _ in _DISCS], abs=2)
    spec, report = compile_shaft_profile(profile, overall_length_mm=800)
    assert report["counts"] == {"shaft_sections": 5, "rotor_disks": 2}
    assert report["scale_status"] == "specified-length"
    assert [p["name"] for p in spec["parts"]] == ["main_shaft", "rotor_disk_01", "rotor_disk_02"]
    shaft, d1, d2 = spec["parts"]
    assert shaft["parameters"]["height"] == 800
    assert d1["parameters"]["inner_radius"] == d2["parameters"]["inner_radius"] == shaft["parameters"]["radius"]
    assert d1["position"][2] == pytest.approx(800*134/518, abs=3)
    assert d2["parameters"]["outer_radius"] == pytest.approx(800*81/518, abs=2)


def test_stepped_shaft_with_nonintersecting_ink_and_inverted_contrast(tmp_path):
    image_path = tmp_path/"scan.jpg"
    drawing = _drawing(_STEPS)
    ImageDraw.Draw(drawing).text((200, 20), "section A-A", fill="black")
    ImageOps.invert(drawing).save(image_path, quality=88)
    spec, report = compile_shaft_profile(trace_shaft_profile(image_path))
    assert report["family"] == "stepped_shaft"
    assert report["counts"]["rotor_disks"] == 0
    assert report["scale_status"] == "nominal-unscaled"
    assert report["dimensions_mm"]["length"] == 600
    assert report["parameter_basis"]["dimensions_mm"]["length"] == "template"
    assert [p["name"] for p in spec["parts"]] == ["main_shaft", "shaft_step_01", "shaft_step_02", "shaft_step_03"]
    assert all(c["role"] == "rotating" for c in report["components"])


@pytest.mark.parametrize("kind", ["plate_with_holes", "eccentric", "rectangle", "ellipse", "taper", "blank"])
def test_reject_ambiguous_or_noncoaxial_images(tmp_path, kind):
    img = Image.new("RGB", (620, 320), "white")
    pen = ImageDraw.Draw(img)
    if kind == "plate_with_holes":
        img = _drawing(_STEPS)
        pen = ImageDraw.Draw(img)
        for x in (164, 350):
            pen.ellipse((x-15, 145, x+15, 175), outline="black", width=3)
    if kind == "eccentric":
        pen.rectangle((20, 146, 580, 174), fill="black")
        pen.rectangle((200, 85, 235, 259), fill="black")
    if kind == "rectangle":
        pen.rectangle((20, 146, 580, 174), fill="black")
    if kind == "ellipse":
        pen.ellipse((20, 100, 580, 220), outline="black", width=2)
    if kind == "taper":
        pen.polygon([(40, 142), (360, 40), (540, 133), (540, 187), (360, 280), (40, 178)], fill="black")
    path = tmp_path/"unrelated.png"
    img.save(path)
    assert trace_shaft_profile(path) is None


def test_origin_binding_and_invalid_length(tmp_path):
    path = tmp_path/"drawing.png"
    _drawing().save(path)
    profile = trace_shaft_profile(path)
    for length in (True, 0, float("nan"), 21000):
        with pytest.raises(ValueError, match="全长"):
            compile_shaft_profile(profile, overall_length_mm=length)
    _drawing(_STEPS).save(path)
    with pytest.raises(ValueError, match="变化"):
        build_shaft_sketch(path, tmp_path/"out", profile=profile)


def test_export_preserves_validation_and_attaches_shaft_model(tmp_path):
    pytest.importorskip("cadquery")
    from make3d.sketch_dynamics import build_sketch_dynamics

    path = tmp_path/"unlabelled.png"
    _drawing().save(path)
    result = build_shaft_sketch(path, tmp_path/"out", bare_shaft=True)
    assert result["workflow"] == "rotating_machine"
    assert result["machine"]["family"] == "disc_rotor"
    assert result["machine"]["bare_shaft"] is True
    assert not result["machine"].get("load_paths")
    files = result["files"]
    qa = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
    assert qa["step_roundtrip_solids"] == qa["glb_roundtrip_parts"] == qa["individual_step_count"] == 3
    audit = qa["assembly_geometry"]
    assert audit["sections_verified"] == 5
    assert audit["brep_volume_mm3"] == pytest.approx(audit["revolved_volume_mm3"])
    with ZipFile(files["parts_zip"]) as archive:
        assert sum(name.endswith(".step") for name in archive.namelist()) == 3
    with Image.open(files["profile_overlay"]) as overlay:
        assert overlay.size == (638, 320)
        assert overlay.getpixel((213, 64))[0] > 100  # First disc's leading edge.
    analysis = build_sketch_dynamics(result, tmp_path/"fe")
    assert analysis["model_type"] == "shaft-beam"
    assert analysis["modal_residual_max"] < 1.e-5
    assert analysis["modes_hz"][0] > 0


def test_default_assembly_has_continuous_frames_and_supported_beam(tmp_path):
    pytest.importorskip("cadquery")
    from make3d.sketch_dynamics import build_sketch_dynamics
    from make3d.engineering_drawing import drawing
    from make3d.fleet_catalog import drawing_inventory

    path = tmp_path/"unlabelled.png"
    _drawing(angle=3).save(path)
    result = build_shaft_sketch(path, tmp_path/"out")
    machine = result["machine"]
    assert machine["bare_shaft"] is False
    audit = machine["geometry_verification"]
    assert audit["solids_verified"] == 3  # the measured rotor before adding the bearings
    assert audit["brep_volume_mm3"] == pytest.approx(audit["revolved_volume_mm3"])
    assert audit["connections"]["rolling_elements"] == 24
    assert audit["connections"]["rigid_groups"] == 2
    assert audit["rotating_solids"] == 5
    assert machine["clearance_mm"]["casing_to_turning_min_radial"] > 0
    parts = json.loads(Path(result["files"]["bom"]).read_bytes())["parts"]
    assert len(parts) == audit["rotating_solids"]+audit["stationary_solids"]
    mounts = [p for p in parts if p["name"].endswith("_mount")]
    assert len(mounts) == 2
    for p in mounts:
        assert p["bounds_mm"][0][1] == pytest.approx(machine["mount_plane_y_mm"])
    analysis = build_sketch_dynamics(result, tmp_path/"fe", defer_runs=True)
    assert analysis["rotor_parts"]["included_count"] == 5
    assert analysis["rotor_parts"]["unresolved_count"] == 0
    loads = analysis["load_paths"]
    assert len(loads) == 2
    assert sum(p["reaction_y_n"] for p in loads) == pytest.approx(loads[0]["rotor_weight_n"])
    for path, side, end in zip(loads, ("front", "rear"), (0, -1)):
        assert path["station_mm"] == pytest.approx(machine["stations"][end]["station_mm"])
        assert path["balanced"] and path["connected"]
        assert path["groups"][-3:] == [side+"_stator_ring", side+"_bearing_casing", side+"_mount"]
        assert sum(e["method"] == "rolling_line" for e in path["links"]) == 2
    assert not list(tmp_path.rglob("sheet.dxf"))
    inventory = drawing_inventory(result)
    assert {p["module"] for p in inventory["parts"]} == {"主轴与轮盘", "承力机匣", "前支承与安装", "后支承与安装"}
    sheet, folder = drawing(result, tmp_path/"out", node="front_mount")
    assert sheet["node"] == "front_mount"
    assert list(tmp_path.rglob("sheet.dxf")) == [folder/"sheet.dxf"]
