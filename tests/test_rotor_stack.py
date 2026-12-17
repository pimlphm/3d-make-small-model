import hashlib
import json

import pytest
from PIL import Image

from make3d.rotor_stack import _check_stack, build_rotor_stack_sketch, compile_rotor_stack
from make3d.stack_support import add_stack_support, check_stack_support, needs_sections


def test_counted_stack_has_independent_cambered_axial_rows_and_exposed_tail():
    spec, report = compile_rotor_stack(24)
    assert report["family"] == "gas_turbine_rotor"
    assert report["counts"] == {"rotor_rows": 24}
    assert report["parameter_basis"]["counts"]["rotor_rows"] == "annotation"
    assert report["parameter_basis"]["dimensions_mm"]["length"] == "template"
    by_name = {part["name"]: part for part in spec["parts"]}
    assert sum(name.endswith("_disc") for name in by_name) == 24
    assert sum(name.endswith("_blades") for name in by_name) == 24
    assert not any("casing" in name or "combustor" in name for name in by_name)
    assert "main_shaft" in by_name and "aft_interstage_sleeve" in by_name
    stations = report["stations"]
    assert stations[-1]["tip_radius_mm"] > stations[0]["tip_radius_mm"] > stations[-2]["tip_radius_mm"]
    gaps = [b["station_mm"] - a["station_mm"] for a, b in zip(stations, stations[1:])]
    assert gaps[-1] > 3*gaps[0]
    assert all(by_name[row["components"][1]]["operation"] == "airfoil_blade_row" for row in stations)


@pytest.mark.parametrize("count", [True, 0, 33, 24.5])
def test_stack_rejects_invalid_or_unbounded_ocr_count(count):
    with pytest.raises(ValueError):
        compile_rotor_stack(count)


def test_unreadable_count_is_disclosed_as_a_twelve_row_template():
    spec, report = compile_rotor_stack(None)
    assert spec["name"] == "Gas_Turbine_Rotor_12_Rows"
    assert len(report["stations"]) == report["counts"]["rotor_rows"] == 12
    assert report["parameter_basis"]["counts"]["rotor_rows"] == "template"
    assert all("图中文字" not in note for note in report["observations"])


def test_native_blade_root_seating_and_nonoverlapping_rows():
    pytest.importorskip("cadquery")
    from make3d.cad import build_cad

    spec, report = compile_rotor_stack(3)
    audit = _check_stack(build_cad(spec), report["stations"])
    assert audit["wheel_rows_with_root_seat"] == audit["axial_wheel_rows_verified"] == 3
    assert audit["minimum_axial_row_envelope_gap_mm"] > 0


def test_receipt_preserves_original_image_and_requests_individual_step_archive(tmp_path, monkeypatch):
    source = tmp_path / "annotation.png"
    Image.new("RGB", (32, 28), "white").save(source)

    def export_stub(spec, folder, *, part_steps, parts_validator, sections, details, progress):
        assert spec["name"] == "Gas_Turbine_Rotor_24_Rows"
        assert part_steps and callable(parts_validator)
        assert len(sections) == 2
        assert set(details) == {part["name"] for part in spec["parts"]}
        assert details["stack_stator_01_vanes"]["module"] == "级间静叶"
        assert "front_mount" in details and "rear_mount" in details
        folder.mkdir()
        report = folder / "validation.json"
        routes = [{"label": label, "connected": True} for label in ("前支承", "后支承")]
        report.write_text(json.dumps({"assembly_geometry": {
            "axial_wheel_rows_verified": 24, "load_paths": routes,
        }}), encoding="utf-8")
        return {"report": str(report), "parts_zip": str(folder / "parts-step.zip")}

    monkeypatch.setattr("make3d.rotor_stack._export_validated", export_stub)
    result = build_rotor_stack_sketch(source, tmp_path / "output", rotor_rows=24)
    assert result["workflow"] == "rotating_machine" and result["status"] == "complete"
    assert result["machine"]["source_image_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert result["machine"]["geometry_verification"]["axial_wheel_rows_verified"] == 24
    assert len(result["machine"]["stationary_rows"]) == 23
    assert all(route["connected"] for route in result["machine"]["load_paths"])
    assert "machine_input" in result["files"] and "parts_zip" in result["files"]


def test_real_stationary_seats_running_clearance_and_fem_bearings(tmp_path):
    pytest.importorskip("cadquery")
    from make3d.cad import _inertia_properties, build_cad
    from make3d.rotor_assembly import shaft_layouts

    rotor, machine = compile_rotor_stack(3)
    revised, sections, _ = add_stack_support(rotor, machine)
    assert not needs_sections(revised["parts"])
    assert rotor["parts"][0]["position"][2] == 0
    assert all(part in revised["parts"] for part in rotor["parts"][1:])
    parts = [part for block in sections for part in build_cad(block)]
    evidence = check_stack_support(parts, machine)
    assert evidence["minimum_rotor_casing_gap_mm"] > 1
    assert len(evidence["stationary_rows"]) == 2
    assert all(row["minimum_axial_gap_mm"] > 0 and row["seat_area_mm2"] > 0
               for row in evidence["stationary_rows"])
    routes = machine["load_paths"] = evidence["load_paths"]
    assert len(routes) == 2
    for route, end in zip(routes, ("front", "rear")):
        assert route["connected"] and route["shaft"] == "main_shaft"
        assert route["groups"][:4] == ["main_shaft", f"{end}_bearing_inner_race",
                                        f"{end}_bearing_rollers", f"{end}_bearing_outer_race"]
        assert route["groups"][-1] == end + "_mount"
        assert all(link["connected"] for link in route["links"])

    bom = []
    for part in parts:
        if part.group == "main_shaft" or part.group.endswith(("bearing_inner_race", "bearing_outer_race")):
            bom.append({"name": part.name, "group": part.group, "volume_mm3": part.shape.Volume(),
                        "axial_inertia": _inertia_properties(part.shape)})
    bom_file = tmp_path / "bom.json"
    bom_file.write_text(json.dumps({"units": "mm", "parts": bom}), encoding="utf-8")
    shafts, census = shaft_layouts(
        {"spec": revised, "machine": machine, "files": {"bom": bom_file}}, revised["parts"][:1], 7850)
    assert shafts["main_shaft"]["supports"] == pytest.approx([route["station_mm"] / 1000 for route in routes])
    assert census["stationary_count"] == 2


def test_measured_projection_changes_relative_geometry_without_claiming_dimensions(tmp_path):
    from PIL import ImageDraw
    image = Image.new("RGB", (540, 350), "white")
    draw = ImageDraw.Draw(image)
    draw.polygon([(40, 45), (105, 45), (340, 88), (340, 101), (429, 101),
                  (429, 54), (498, 54), (498, 258), (429, 258), (429, 210),
                  (340, 210), (340, 222), (105, 265), (40, 265)], fill="black")
    draw.rectangle([0, 318, 540, 350], fill="black")
    path = tmp_path/"rotor.png"
    image.save(path)
    spec, report = compile_rotor_stack(24, image_path=path)
    assert report["parameter_basis"]["dimensions_mm"]["length"].startswith("projected")
    assert not report["projected_outline"]["scale_verified"]
    assert len(report["projected_outline"]["projected_diameters_px"]) == 45
    assert report["stations"][0]["tip_radius_mm"] > report["stations"][-1]["tip_radius_mm"]
    blades = [row for row in spec["parts"] if row["operation"] == "airfoil_blade_row"]
    assert blades[0]["parameters"]["tip_chord"] > blades[0]["parameters"]["root_chord"]
    assert blades[0]["rotation"] != blades[1]["rotation"]
    assert blades[-1]["parameters"]["count"] >= 70
    for station, row in zip(report["stations"], blades):
        assert row["cuts"][0]["parameters"]["radius"] == station["root_radius_mm"]


def test_array_mesh_copy_tracks_moved_phase_and_tilted_coordinate_frames():
    pytest.importorskip("cadquery")
    import numpy as np
    from make3d.cad import build_cad, _row_preview

    spec, _ = compile_rotor_stack(24)
    row = next(p for p in spec["parts"] if p["name"] == "stack_rotor_02_blades")
    row["parameters"]["count"] = 4
    row["position"] = [21, -15, 327]
    spec["parts"] = [row]
    for tilt in [0, 27]:
        row["rotation"][1] = tilt
        masters = {}
        for i, part in enumerate(build_cad(spec)):
            # Request exact B-rep bounds before OCCT caches triangulation deflection.
            box = part.shape.BoundingBox()
            mesh, tolerance, reused = _row_preview(part, row, .06, masters)
            assert reused == (tilt == 0 and i > 0)
            assert mesh.volume > 0 and mesh.is_watertight
            assert tolerance == .06
            assert np.allclose(mesh.bounds*1000,
                               [[box.xmin, box.ymin, box.zmin], [box.xmax, box.ymax, box.zmax]], atol=.2)
