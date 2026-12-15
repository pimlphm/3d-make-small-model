"""Physics checks independent of the rotor plotting and CAD export paths."""
import json
import math
import numpy as np
import pytest

from make3d.rotor_assembly import shaft_layouts
from make3d.sketch_dynamics import MATERIAL, _shaft


def test_rigid_disk_keeps_force_moment_and_physical_polar_inertia():
    rho = MATERIAL["density_kg_m3"]
    shaft = {"name":"main_shaft", "operation":"cylinder", "position":[0,0,0],
             "parameters":{"radius":10,"height":500}}
    base = _shaft(shaft,32)
    layout = {"supports":[0,.5], "steps":[], "disks":[
        {"group":"impeller", "mass_kg":2., "station_m":-.03, "jd_kg_m2":.05,"jp_kg_m2":.091}]}
    loaded = _shaft(shaft,32,layout)
    change = (loaded["M"]-base["M"]).toarray()
    assert change[0,0] == pytest.approx(2)
    assert change[0,1] == pytest.approx(-.06)
    assert change[1,1] == pytest.approx(.05+2*.03**2)
    assert loaded["disk_polar_kg_m2"].sum() == pytest.approx(.091)
    assert loaded["source"]["mass_kg"] == pytest.approx(2+rho*math.pi*.01**2*.5)
    assert (loaded["K"]-base["K"]).nnz == 0


def test_stepped_section_is_distributed_and_support_stations_are_exact():
    shaft = {"name":"main_shaft", "operation":"cylinder", "position":[0,0,0],
             "parameters":{"radius":10,"height":500}}
    settings = {"supports":[.063,.412], "steps":[(.122,.252,.02)], "disks":[]}
    part = _shaft(shaft,32,settings)
    assert part["nodes"][part["support_nodes"],2] == pytest.approx([.063,.412])
    assert set(part["outer_radii_m"]) == {.01,.02}
    assert part["source"]["mass_kg"] == pytest.approx(MATERIAL["density_kg_m3"]*math.pi*(.01**2*.37+.02**2*.13))
    assert part["disk_mass_kg"].sum() == 0


def test_engine_role_disposition_never_adds_stationary_or_ambiguous_mass(tmp_path):
    shaft = {"name":"main_shaft","position":[0,0,0],"parameters":{"height":500}}
    hp = {"name":"high_pressure_shaft","position":[0,0,150],"parameters":{"height":250}}
    names = ["compressor_rotor_1","compressor_stator_1","core_rotor_drum","fan_disk"]
    parts = [shaft,hp]+[{"name":s} for s in names]
    path = tmp_path/"bom.json"
    bom = [{"name":p["name"],"group":p["name"],"volume_mm3":100,
            "axial_inertia":{"centroid_mm":[0,0,230],"polar_per_mass_mm2":19,"diametral_per_mass_mm2":11}}
           for p in parts]
    path.write_text(json.dumps({"units":"mm","parts":bom}),encoding="utf8")
    receipt = {"spec":{"parts":parts},"workflow":"engine_structure","files":{"bom":str(path)}}
    layouts,audit = shaft_layouts(receipt,[shaft,hp],7850.)
    assert audit["included_count"] == 4 and audit["unresolved_count"] == audit["stationary_count"] == 1
    assert [r["name"] for r in layouts["main_shaft"]["disks"]] == ["fan_disk"]
    assert [r["name"] for r in layouts["high_pressure_shaft"]["disks"]] == ["compressor_rotor_1"]
    assert np.isclose(layouts["main_shaft"]["disks"][0]["mass_kg"],.000785)
