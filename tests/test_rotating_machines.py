import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from make3d.cad import build_cad
from make3d.rotating_machines import (MACHINE_FAMILIES, _check_running_clearance, compile_rotating_machine,
                                     export_rotating_machine)


def recipe(family, dimensions=None, counts=None):
    return {"name": "MachineSample", "family": family,
            "dimensions_mm": {"length": None, "outer_diameter": None, "shaft_diameter": None, "port_diameter": None,
                              **(dimensions or {})},
            "counts": {"compressor_stages": None, "turbine_stages": None, "impeller_blades": None, **(counts or {})},
            "observations": ["Controlled engineering sketch fixture"]}


def test_measured_dimensions_counts_and_template_sources_are_distinct():
    sketch = recipe("industrial_gas_turbine", {"length": 3200, "outer_diameter": 1200, "shaft_diameter": 150},
                    {"compressor_stages": 3, "turbine_stages": 1})
    spec, report = compile_rotating_machine(sketch)
    assert report["dimensions_mm"] == sketch["dimensions_mm"]
    assert report["counts"] == sketch["counts"]
    assert report["parameter_basis"]["dimensions_mm"] == {"length": "annotation", "outer_diameter": "annotation",
                                                               "shaft_diameter": "annotation", "port_diameter": "not_applicable"}
    by_name = {part["name"]: part for part in spec["parts"]}
    assert by_name["main_shaft"]["parameters"] == {"radius": 75, "height": 3200}
    assert by_name["outer_casing"]["parameters"]["outer_radius"] == 600
    assert len([name for name in by_name if name.startswith("compressor_") and name.endswith("_disk")]) == 3
    assert len([name for name in by_name if name.startswith("power_turbine_") and name.endswith("_disk")]) == 1
    assert not report["engineering_design_verified"]


@pytest.mark.parametrize("spec,message", [
    (recipe("centrifugal_pump", {"shaft_diameter": True}), "shaft_diameter"),
    (recipe("centrifugal_pump", {"length": 400, "outer_diameter": 400, "shaft_diameter": 85, "port_diameter": 12}), "流道"),
    (recipe("electric_motor", {"port_diameter": 40}), "接管口径"),
    (recipe("centrifugal_compressor", counts={"compressor_stages": 2}), "单级"),
])
def test_unsupported_or_inconsistent_annotations_are_rejected(spec, message):
    with pytest.raises(ValueError, match=message):
        compile_rotating_machine(spec)


@pytest.mark.parametrize("family", MACHINE_FAMILIES)
def test_procedural_families_have_separate_positive_clearance_solids(family):
    spec, report = compile_rotating_machine(recipe(family))
    assert report["parameter_basis"]["dimensions_mm"]["length"] == "template"
    assert report["parameter_basis"]["dimensions_mm"]["outer_diameter"] == "template"
    parts = build_cad(spec)
    checks = _check_running_clearance(parts, report)
    assert checks["minimum_exact_clearance_mm"] > 0
    assert checks["stationary_solids"] + checks["rotating_solids"] == len(parts)
    assert checks["exact_brep_pairs_checked"] > 0
    assert all(part.shape.isValid() and len(part.shape.Solids()) == 1 for part in parts)
    if family in {"centrifugal_pump", "centrifugal_compressor"}:
        import cadquery as cq

        stationary = {part.name: part.shape for part in parts if part.name in
                      {"volute_casing", "discharge_casing", "outlet_nozzle"}}
        radius = report["dimensions_mm"]["outer_diameter"]/2
        exit_z = report["dimensions_mm"]["length"]*.475
        for ratio in (.90, .96, 1.0, 1.24):
            assert all(not solid.isInside(cq.Vector(ratio*radius, 0, exit_z)) for solid in stationary.values())


def test_radial_machine_exports_independent_step_parts_and_report(tmp_path):
    import cadquery as cq

    source = recipe("centrifugal_pump", {"length": 520, "outer_diameter": 360, "shaft_diameter": 35, "port_diameter": 80},
                    {"impeller_blades": 5})
    export = export_rotating_machine(source, tmp_path)
    saved = json.loads(Path(export["files"]["machine_report"]).read_bytes())
    assert saved["geometry_verification"]["minimum_exact_clearance_mm"] > 0
    assert saved["counts"]["impeller_blades"] == 5
    bom = json.loads(Path(export["files"]["bom"]).read_bytes())["parts"]
    with ZipFile(export["files"]["parts_zip"]) as parts:
        manifest = json.loads(parts.read("index.json"))
        assert len(manifest["parts"]) == len(bom)
        names = {entry["name"] for entry in manifest["parts"]}
        assert names == {entry["name"] for entry in bom}
        assert "inlet_nozzle" in names and "outlet_nozzle" in names and "main_shaft" in names
        assert len([name for name in names if name.startswith("impeller_blade_")]) == 5
        for part in manifest["parts"]:
            body = parts.read(part["path"])
            assert body.startswith(b"ISO-10303-21")
            assert hashlib.sha256(body).hexdigest() == part["sha256"]
            sample = tmp_path/"roundtrip.step"
            sample.write_bytes(body)
            solid, = cq.importers.importStep(str(sample)).solids().vals()
            assert solid.isValid() and solid.Volume() > 0
    assert export_rotating_machine(source, tmp_path)["files"] == export["files"]


def test_axial_fan_preserves_blade_count_and_exports_twisted_individual_blades(tmp_path):
    import cadquery as cq

    source = recipe("axial_fan", {"length": 510, "outer_diameter": 680, "shaft_diameter": 66},
                    {"impeller_blades": 7})
    export = export_rotating_machine(source, tmp_path)
    report = export["report"]
    assert report["family_label"] == "轴流风机"
    assert report["counts"]["impeller_blades"] == 7
    assert report["parameter_basis"]["counts"]["impeller_blades"] == "annotation"
    fan = next(part for part in export["spec"]["parts"] if part["name"] == "fan_rotor")
    assert fan["operation"] == "airfoil_blade_row"
    assert fan["parameters"]["stagger_root_deg"] != fan["parameters"]["stagger_tip_deg"]
    assert fan["parameters"]["camber_ratio"] > 0
    assert report["geometry_verification"]["minimum_exact_clearance_mm"] > 0
    assert report["clearance_mm"]["nominal_fan_tip_to_duct_radial"] > 0
    with ZipFile(export["files"]["parts_zip"]) as archive:
        index = json.loads(archive.read("index.json"))
        blades = [part for part in index["parts"] if part["group"] == "fan_rotor"]
        assert len(blades) == 7
        assert {entry["name"] for entry in index["parts"]} >= {"fan_casing", "fan_wheel_hub", "main_shaft", "rear_support_strut_4"}
        blade_path = tmp_path/"first_fan_blade.step"
        blade_path.write_bytes(archive.read(blades[0]["path"]))
        blade, = cq.importers.importStep(str(blade_path)).solids().vals()
        assert blade.isValid() and blade.Volume() > 0
