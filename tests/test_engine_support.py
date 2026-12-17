"""Path continuity from nominal shaft journals to the engine installation rings."""
import json
from pathlib import Path

import pytest

from make3d.cad import build_cad, validate_cad
from make3d.concept import compile_concept_recipe
from make3d.engine_support import complete_engine, read_paths, routes_for
from make3d.fast_sketch import inferred_axial_recipe
from make3d.load_path import audit_routes


def _input():
    return inferred_axial_recipe(Path(__file__).parents[1] / "examples/sketch-engine.png")


def test_measured_wheels_and_sleeve_are_mated_with_known_bearing_positions():
    recipe, profile = _input()
    spec = compile_concept_recipe(recipe, profile)
    groups = {p["name"]:p for p in spec["parts"]}
    routes = routes_for(spec)
    assert len(routes) == 2
    for path in routes:
        assert path["shaft"] == path["groups"][0] == "main_shaft"
        assert path["groups"][1].endswith("_bearing_inner_race")
        assert path["groups"][-1].endswith("_mount")
        seat = groups[path["groups"][-1]]
        assert seat["cuts"][0]["operation"] == "cylinder_row"
    assert "fan_stator" in routes[0]["groups"]
    assert {"core_casing_turbine","outer_casing_aft"} <= set(routes[1]["groups"])
    drum = groups["core_rotor_drum"]
    assert drum["operation"] == "tube"
    assert drum["parameters"]["inner_radius"] == groups["main_shaft"]["parameters"]["radius"]
    assert routes[0]["station_mm"] < drum["position"][2]
    assert drum["position"][2] + drum["parameters"]["height"] < routes[1]["station_mm"]
    for kind in ("compressor","turbine"):
        for number,z in enumerate(profile["blade_bands"][kind],1):
            disk = groups[f"{kind}_rotor_{number}_disk"]
            assert disk["parameters"]["bore_radius"] == drum["parameters"]["outer_radius"]
            assert disk["position"][2] == pytest.approx(z*recipe["length_mm"])
            assert groups[f"{kind}_stator_{number}"]["cuts"][0]["operation"] == "revolve"


@pytest.mark.parametrize("measured",[True,False])
def test_both_journals_connect_through_real_casings_to_machined_mounts(measured):
    pytest.importorskip("cadquery")
    recipe,profile = _input()
    if not measured:
        recipe.update(compressor_start_fraction=.24, turbine_end_fraction=.83)
    spec = compile_concept_recipe(recipe,profile if measured else None)
    paths = routes_for(spec)
    keep = {name for path in paths for name in path["groups"]}
    parts = build_cad({**spec,"parts":[p for p in spec["parts"] if p["name"] in keep]})
    audit = audit_routes(parts,paths)
    assert len(audit) == 2
    for path in audit:
        assert path["connected"], path
        assert len(path["links"]) >= 7
        assert [link["method"] for link in path["links"]].count("rolling_line") == 2
        assert path["links"][-1]["area_mm2"] > 0


def test_export_receipt_uses_audited_connections_including_on_cached_cad(tmp_path):
    report = tmp_path/"validation.json"
    path = dict(shaft="main_shaft", station_mm=146., connected=False, links=[])
    report.write_text(json.dumps({"assembly_geometry":{"load_paths":[path]}}))
    assert read_paths({"report":str(report)}) == [path]
    assert read_paths({}) == []


def test_bearing_bays_blocked_by_core_rows_remain_unverified():
    from make3d.engine_geometry import compile_engine_geometry
    recipe, profile = _input()
    source = compile_engine_geometry(recipe,profile)
    fan = next(p for p in source["parts"] if p["name"]=="fan_disk")
    fan["parameters"]["rim_width"]=recipe["length_mm"]
    result = complete_engine(source)
    assert result["parts"] == source["parts"]
    assert not routes_for(result)
    assert "未补出" in result["assumptions"][-1]
    validate_cad(result)


def test_volume_refinement_retains_tolerance(monkeypatch):
    pytest.importorskip("cadquery")
    from make3d.blade_geometry import measure_volume

    class Shape:
        wrapped = None
        def Solids(self):
            return [self]

    class Integrator:
        values = []
        @classmethod
        def VolumePropertiesGK_s(cls, shape, properties, **kwargs):
            calls.append(kwargs["Eps"])
            properties.SetMass(cls.values.pop(0))
            return 1e-10

    class Props:
        def SetMass(self, volume):
            self.volume = volume
        def Mass(self):
            return self.volume

    import OCP.BRepGProp, OCP.GProp
    monkeypatch.setattr(OCP.BRepGProp, "BRepGProp", Integrator)
    monkeypatch.setattr(OCP.GProp, "GProp_GProps", Props)
    calls = []
    Integrator.values = [1.,1.01,1.01000001]
    result = measure_volume(Shape())
    assert calls == [1e-7,1e-9,1e-11]
    assert result["successive_relative_change"] <= result["relative_change_limit"] == 5e-7
    Integrator.values = [1.,1.01,1.02]
    with pytest.raises(ValueError,match="did not converge"):
        measure_volume(Shape())


@pytest.mark.parametrize("kind", ["axial_compressor", "axial_turbine"])
def test_dedicated_axial_machine_has_two_bearing_frames_without_a_fan(kind):
    recipe,_=_input()
    recipe.update(model_kind=kind, compressor_stages=int(kind=="axial_compressor"),
                  turbine_stages=int(kind=="axial_turbine"))
    spec=compile_concept_recipe(recipe)
    groups={p["name"]:p for p in spec["parts"]}
    routes=routes_for(spec)
    assert len(routes)==2
    assert all({"outer_cover","core_cover"}<=set(route["groups"]) for route in routes)
    assert "fan_stator" not in groups
    assert next(p for name,p in groups.items() if name.endswith("_guide"))["cuts"]

