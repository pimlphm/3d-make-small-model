"""Shared faces count as fixed joints. A curved edge or small gap cannot stand in for a seat."""
import pytest
from make3d.cad import BuiltPart, build_cad
from make3d.rotating_machines import template_recipe, compile_rotating_machine
from make3d.solid_connections import verify_connections


def _joint(dx,dy):
    import cadquery as cq
    parts = [BuiltPart(n,n,"box",cq.Solid.makeBox(10,10,10).translate(xyz),[1]*4)
             for n,xyz in (("shaft",(0,0,0)),("seat",(dx,dy,0)),("base",(60,0,0)),
                           ("shell",(70,0,0)))]
    return verify_connections(parts, [{"id":p.group,"role":"rotating" if i<2 else "stationary"}
                                      for i,p in enumerate(parts)])


def test_contact_rejects_partial_volume_intersection_and_edge_contact():
    info = _joint(10,4)
    assert info["rigid_groups"]==2
    assert sorted(link["area_mm2"] for link in info["interfaces"])==pytest.approx([60,100])
    with pytest.raises(ValueError,match="断开"):
        _joint(10,10)
    with pytest.raises(ValueError,match="断开"):
        _joint(10.01,0)
    with pytest.raises(ValueError,match="穿插"):
        _joint(9.99,0)


def test_check_roller_members_individually():
    spec,model = compile_rotating_machine(template_recipe("electric_motor"))
    parts = build_cad(spec)
    result = verify_connections(parts,model["components"])
    assert result["rolling_elements"]==24
    assert sum(item["method"]=="rolling_line" for item in result["interfaces"])==48
    contacts = {frozenset((item["a"],item["b"])) for item in result["interfaces"]}
    for a,b in [("motor_bolts_000","motor_nuts_000"), ("motor_bolts_000","rear_end_cover"),
                ("motor_nuts_000","front_end_cover"), ("terminal_saddle","terminal_box"),
                ("terminal_saddle","motor_casing"), ("slot_liner_01","stator_winding_000")]:
        assert frozenset((a,b)) in contacts
    roller = next(p for p in parts if p.name=="rear_bearing_rollers_000")
    roller.shape = roller.shape.translate((.04,0,0))
    with pytest.raises(ValueError,match="滚道"):
        verify_connections(parts,model["components"])


def test_max_stages_fit_budget():
    recipe = template_recipe("industrial_gas_turbine")
    recipe["counts"].update(compressor_stages=12,turbine_stages=6)
    compile_rotating_machine(recipe)
