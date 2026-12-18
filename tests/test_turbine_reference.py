"""Reference-view gas turbines must remain editable, connected rotating assemblies."""
import json
from pathlib import Path

import pytest

from make3d.rotating_machines import template_recipe
from make3d.turbine_reference import compile_turbine_reference, build_turbine_reference


def test_ground_turbine_keeps_tapered_stages_and_observation_sources():
    spec, machine = compile_turbine_reference(ratio=3.2, compressor_stages=10, turbine_stages=3)
    parts = {p["name"]: p for p in spec["parts"]}
    assert machine["dimensions_mm"]["length"] == pytest.approx(3.2*machine["dimensions_mm"]["outer_diameter"])
    assert machine["parameter_basis"]["dimensions_mm"]["length"] == "estimated-aspect-ratio"
    assert machine["parameter_basis"]["counts"]["compressor_stages"] == "estimated-visible-rows"
    assert len(parts) == len(machine["components"])
    assert "support_bed" in parts and "fuel_feed_pipes" in parts
    assert parts["main_shaft"]["position"][2] < parts["inlet_lip"]["position"][2]
    for section, count, grows in (("compressor",10,False), ("power_turbine",3,True)):
        tips = []
        for i in range(1,count+1):
            stage = f"{section}_{i:02d}"
            tips.append(parts[stage+"_rotor_blade"]["parameters"]["tip_radius"])
            assert parts[stage+"_disk"]["operation"] == "revolve"
            assert parts[stage+"_stator_vane"]["cuts"]
        assert all((b>a)==grows for a,b in zip(tips,tips[1:]))
    # The largest supported row counts must fit the bounded CAD compiler.
    compile_turbine_reference(compressor_stages=12,turbine_stages=6)


def test_reference_never_replaces_explicit_dimensions_or_counts():
    data = template_recipe("industrial_gas_turbine")
    data["dimensions_mm"].update(length=3700,outer_diameter=1150)
    data["counts"]["compressor_stages"] = 7
    spec, report = compile_turbine_reference(recipe=data,ratio=2.,compressor_stages=9)
    assert report["counts"]["compressor_stages"] == 7
    assert report["dimensions_mm"]["length"] == 3700
    assert report["parameter_basis"]["counts"]["compressor_stages"] == "annotation"
    assert report["parameter_basis"]["counts"]["turbine_stages"] == "template"
    assert not report["engineering_design_verified"]


def test_turbine_preview_and_exact_assembly(tmp_path):
    from PIL import Image
    import trimesh
    from make3d.fleet_catalog import drawing_inventory
    from make3d.sketch_dynamics import build_sketch_dynamics

    # Exercise the compiler after routing. No classifier runs in this test.
    image = tmp_path/"reference.png"
    Image.new("RGB",(100,64),"white").save(image)
    samples = []
    result = build_turbine_reference(image,tmp_path,ratio=3.2,compressor_stages=1,turbine_stages=1,
                                     on_preview=samples.append)
    mesh = trimesh.load(samples[0]["files"]["glb"],force="scene")
    assert len(mesh.geometry)==len(result["spec"]["parts"])
    assert all(body.is_watertight for body in mesh.geometry.values())
    verified = json.loads(Path(result["files"]["report"]).read_bytes())
    assert verified["step_roundtrip_verified"]
    assert verified["solid_count"]==len(drawing_inventory(result)["parts"])
    geometry = verified["assembly_geometry"]
    assert geometry["coaxial_pattern_pairs"] > 0
    assert geometry["minimum_exact_clearance_mm"] > 0
    paths = geometry["connections"]["load_paths"]
    assert len(paths)==2 and all(p["connected"] for p in paths)
    fe = build_sketch_dynamics(result,tmp_path/"dynamics",defer_runs=True)
    assert fe["model_type"]=="shaft-beam" and fe["rotor_parts"]["unresolved_count"]==0
