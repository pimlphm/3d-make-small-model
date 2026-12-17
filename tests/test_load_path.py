"""Regression checks for support geometry and reduced reaction recovery."""
import copy
import numpy as np
import pytest

from make3d.load_path import support_loads, audit_routes
from make3d.sketch_dynamics import _shaft


def test_weight_reactions_at_actual_supports_with_overhang():
    beam = {"name":"main_shaft", "operation":"cylinder", "position":[0,0,0],
            "parameters":{"height":1000., "radius":25.}}
    layout={"supports":[.1,.75],"steps":[],"disks":[]}
    sol = _shaft(beam,32,layout)
    routes = [dict(label=str(z), shaft="main_shaft", station_mm=z, connected=True,
                   groups=["main_shaft","seat"],links=[]) for z in [100,750]]
    front, rear = support_loads([sol], routes)
    weight = np.pi*.025**2*7850*9.80665
    assert front["reaction_y_n"] == pytest.approx(weight*.25/.65)
    assert rear["reaction_y_n"] == pytest.approx(weight*.4/.65)
    assert front["balanced"] and rear["balanced"] and front["connected"] and rear["connected"]
    # A matching name cannot excuse a station mismatch.
    assert not support_loads([sol], [{**routes[0],"station_mm":103}])[0]["connected"]


def test_geometric_gaps_and_interference_break_the_path():
    from make3d.cad import build_cad
    def tube(name,inner,outer):
        return dict(name=name,operation="tube",parameters=dict(inner_radius=inner,outer_radius=outer,height=20),
                    color=[.4,.5,.6,1],rotation=[0,0,0],position=[0,0,0])
    spec={"name":"seat","units":"mm","assumptions":[],"parts":[tube("support",8,15),tube("case",15,23)]}
    path={"groups":["support","case"],"label":"座面","shaft":"main_shaft","station_mm":10.}
    contact=audit_routes(build_cad(spec),[path])[0]
    assert contact["connected"]
    assert contact["links"][0]["area_mm2"]==pytest.approx(2*np.pi*15*20)
    for offset in (.1,-.1):
        bad=copy.deepcopy(spec)
        bad["parts"][1]["parameters"]["inner_radius"]+=offset
        assert not audit_routes(build_cad(bad), [path])[0]["connected"]
    assert not audit_routes(build_cad(spec),[{**path,"groups":["support","absent"]}])[0]["connected"]


def test_civil_routes_end_at_real_casing_flanges():
    from make3d.civil_paths import verified_civil_routes
    routes = verified_civil_routes()
    assert len(routes)==4
    assert {p["station_mm"] for p in routes}=={705,1260,2930,3930}
    assert all(p["connected"] and p["boundary"]=="casing_flange" for p in routes)
    for row in routes:
        assert sum(edge["method"]=="rolling_line" for edge in row["links"])==2
        assert row["links"][-1]["area_mm2"]>0
        assert all(one["b"]==two["a"] for one,two in zip(row["links"],row["links"][1:]))
