"""Regression checks against exact CAD coordinates, independent of sheet scale."""
import json
import math

import pytest

from make3d.drawing_views import DrawingProjector, _orientation


def _projector(tmp_path,item,boxes):
    rows=[dict(name=name,group=item["name"],operation=item["operation"],bounds_mm=bounds)
          for name,bounds in boxes.items()]
    bom=tmp_path/"bom.json"
    bom.write_text(json.dumps(dict(units="mm",parts=rows)),encoding="utf8")
    # No mesh is available. Each test exercises parameter-based geometry.
    return DrawingProjector({"files":{"bom":str(bom)},"spec":{"parts":[item]}})


def test_first_angle_in_assembly_coordinates():
    # The near (-X) face is at the bottom of the plan and right of the left view.
    point=(-12,8,24)
    for key,expected in [("front",(24,8,12)),("top",(24,-12,8)),
                         ("end",(12,8,-24)),("right",(-12,8,24))]:
        axes,signs=_orientation(key)
        assert tuple(point[i]*s for i,s in zip(axes,signs))==expected


def test_roller_uses_selected_occurrence_axis(tmp_path):
    item=dict(name="bearing_rollers",operation="cylinder_row",position=[3,5,7],
              rotation=[0,0,90],parameters=dict(orbit_radius=25,count=4,height=12,radius=2))
    projector=_projector(tmp_path,item,{"bearing_rollers_000":[[1,28,7],[5,32,19]],
                                        "bearing_rollers_001":[[-24,3,7],[-20,7,19]]})
    for index,x,y in [(0,3,30),(1,-22,5)]:
        view=projector.project(f"bearing_rollers_{index:03d}")
        assert view["end"]["circles"]==[[-x,y,2]]
        assert view["section"]["plane_x_mm"]==x
        assert not view["section"]["hatch"]
        for key,offset in [("front",y),("top",x)]:
            assert view[key]["bounds"]==[7,offset-2,19,offset+2]
            assert len(view[key]["visible"])==4
            assert not view[key]["hidden"]


def test_shaft_keyseat_occlusion_and_floor(tmp_path):
    slot=dict(operation="box",position=[0,9,25],parameters=dict(size=[6,4,20]))
    item=dict(name="main_shaft",operation="cylinder",position=[3,4,8],
              parameters=dict(radius=10,height=60),cuts=[slot])
    v=_projector(tmp_path,item,{"main_shaft":[[-7,-6,8],[13,14,68]]}).project()
    lip=4+math.sqrt(91)
    assert v["front"]["hidden"]==[[[23,lip],[23,11],[43,11],[43,lip]]]
    assert [23,lip] in v["front"]["visible"][0]
    assert not v["top"]["hidden"]
    assert [[23,0],[43,0],[43,6],[23,6],[23,0]] in v["top"]["visible"]
    assert v["end"]["circles"]==[[-3,4,10]]
    assert v["end"]["hidden"]==[[[-6,lip],[-6,11],[0,11],[0,lip]]]
    assert not v["section"]["hatch"]
    assert [23,11] in v["section"]["visible"][0]


def test_drilled_shaft_does_not_draw_tool_overtravel(tmp_path):
    drill=dict(operation="cylinder",position=[0,0,-3],parameters=dict(radius=4,height=55))
    item=dict(name="main_shaft",operation="cylinder",position=[0,0,5],
              parameters=dict(radius=10,height=40),cuts=[drill])
    v=_projector(tmp_path,item,{"main_shaft":[[-10,-10,5],[10,10,45]]}).project()
    for key in ("front","top"):
        assert sorted(v[key]["hidden"])==[[[5,-4],[45,-4]],[[5,4],[45,4]]]
    assert v["end"]["circles"]==[[0,0,4],[0,0,10]]
    assert v["section"]["hatch"]
    assert all(abs((a[1]+b[1])/2)>=4 for a,b in v["section"]["hatch"])


def test_disk_recess_and_bores_end_at_web_faces(tmp_path):
    profile=[[3,-5],[7,-5],[7,-2],[17,-2],[17,-5],[20,-5],
             [20,5],[17,5],[17,2],[7,2],[7,5],[3,5]]
    holes=dict(operation="cylinder_row",parameters=dict(radius=2,count=4,orbit_radius=12,height=16),
               position=[0,0,-8])
    item=dict(name="disk",operation="revolve",position=[0,0,20],
              parameters=dict(profile=profile,angle=360),cuts=[holes])
    view=_projector(tmp_path,item,{"disk":[[-20,-20,15],[20,20,25]]}).project()
    assert len(view["end"]["circles"])==8
    assert [-12,0,2] in view["end"]["circles"]
    assert not view["end"]["hidden_circles"]
    for key in ("front","top"):
        hidden=view[key]["hidden"]
        assert [[15,3],[25,3]] in hidden and [[15,-3],[25,-3]] in hidden
        holes=[p for p in hidden if p[0][0]==18 and p[1][0]==22]
        assert sorted(p[0][1] for p in holes)==pytest.approx([-14,-10,-2,2,10,14])
        assert all(a[1]==b[1] for a,b in holes)
        assert [[18,-17],[18,17]] in hidden
        assert [[18,-17],[18,17]] not in view[key]["visible"]
    cut=view["section"]
    assert len(cut["visible"])==4
    assert all(path[0]==path[-1] for path in cut["visible"])
    assert cut["hatch"]
    for (a,b),(c,d) in cut["hatch"]:
        assert abs(c-a)==pytest.approx(abs(d-b))
        level=abs((b+d)/2)
        assert 3<=level<=20 and not 10<level<14


def test_groove_root_occluded_in_end_view(tmp_path):
    profile=[[2,0],[8,0],[8,3],[6,4],[6,5],[8,6],[8,9],[2,9]]
    item=dict(name="grooved_rim",operation="revolve",position=[0,0,0],
              parameters=dict(profile=profile,angle=360))
    view=_projector(tmp_path,item,{"grooved_rim":[[-8,-8,0],[8,8,9]]}).project(section=False)
    assert view["section"] is None
    assert view["end"]["hidden_circles"]==[[0,0,6]]
    assert view["end"]["circles"]==[[0,0,2],[0,0,8]]
    assert [[3,8],[4,6]] in view["front"]["visible"]
    assert [[0,2],[9,2]] in view["front"]["hidden"]
