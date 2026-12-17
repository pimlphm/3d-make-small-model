"""Longitudinal projection in assembly coordinates, independently of sheet layout."""
import json
import numpy as np
import pytest

from make3d.drawing_views import DrawingProjector, project_views


def _receipt(tmp_path, rows, parts):
    bom=tmp_path/"bom.json"
    bom.write_text(json.dumps(dict(units="mm",parts=rows)),encoding="utf8")
    return dict(files=dict(bom=str(bom)),spec=dict(parts=parts))


def _tube(tmp_path):
    spec=dict(name="sleeve",operation="tube",position=[19,27,41],
              parameters=dict(height=30,outer_radius=10,inner_radius=4))
    row=dict(name="sleeve",group="sleeve",bounds_mm=[[9,17,41],[29,37,71]])
    return _receipt(tmp_path,[row],[spec])


def test_bore_shows_rear_rims_only_on_projected_sections(tmp_path):
    receipt=_tube(tmp_path)
    p=DrawingProjector(receipt)
    legacy=p.project(section=True)["section"]
    assert len(legacy["visible"])==2
    assert "section_mode" not in legacy
    assert p.project(section=False)["section"] is None
    v=project_views(receipt,node_name="sleeve",section=False,section_mode="full")
    s=v["section"]
    assert s["section_mode"]==v["section_mode"]=="full"
    assert v["axis_mm"]==s["axis_mm"]==[19,27]
    assert (s["plane_x_mm"],s["axis_y_mm"])==(19,27)
    assert [[41,23],[41,31]] in s["visible"]
    assert [[71,23],[71,31]] in s["visible"]
    assert not s["hidden"] and s["hatch"]
    assert all(abs((a[1]+b[1])/2-27)>=4 for a,b in s["hatch"])
    with pytest.raises(ValueError):
        p.project(section_mode="partial")


def test_half_reuses_geometry_and_splits_at_actual_axis(tmp_path,monkeypatch):
    p=DrawingProjector(_tube(tmp_path))
    full=p.project(section_mode="full")
    full["section"]["visible"].clear()
    monkeypatch.setattr(p,"_views",lambda *args:pytest.fail("Repeated projection"))
    v=p.project(section_mode="half")
    s=v["section"]
    assert s["section_mode"]=="half" and s["hatch"]
    assert all(y<=27 for path in s["hatch"] for x,y in path)
    assert [[41,37],[71,37]] in s["visible"]
    assert any((41,23) in map(tuple,path) for path in s["visible"])
    assert not any(y==31 for path in s["visible"] for x,y in path)
    assert not any(all(y==27 for x,y in path) for path in s["visible"])
    assert not s["hidden"] and v["front"]["hidden"]
    json.dumps(v,allow_nan=False)


def test_outer_shoulder_does_not_cut_a_constant_bore(tmp_path):
    profile=[[3,0],[6,0],[6,10],[9,10],[9,20],[3,20]]
    row=dict(name="hub",group="hub",bounds_mm=[[-9,-9,0],[9,9,20]])
    spec=dict(name="hub",operation="revolve",position=[0,0,0],parameters=dict(profile=profile,angle=360))
    s=project_views(_receipt(tmp_path,[row],[spec]),section_mode="full")["section"]
    assert [[0,-3],[0,3]] in s["visible"]
    assert not any(a[0]==b[0]==10 and min(a[1],b[1])<=0<=max(a[1],b[1])
                   for path in s["visible"] for a,b in zip(path,path[1:]))


def _blocks(tmp_path,boxes):
    import trimesh
    geometry={}
    rows=[]
    for name,lo,hi in boxes:
        rows.append(dict(name=name,group=name,bounds_mm=[lo,hi]))
        mesh=trimesh.creation.box(extents=np.subtract(hi,lo))
        geometry[name]=(np.asarray(mesh.vertices)+np.mean([lo,hi],axis=0),
                        np.asarray(mesh.faces,dtype=np.int32))
    projector=DrawingProjector(_receipt(tmp_path,rows,[]))
    projector.geometry=geometry
    return projector


def test_cut_occludes_buried_edges_and_keeps_visible_rear_features(tmp_path):
    p=_blocks(tmp_path,[("removed",[-12,-7,-7],[-9,7,7]),
                        ("wall",[-2,-4,-4],[2,4,4]),
                        ("buried",[4,-2,-2],[6,2,2]),
                        ("rear",[4,-10,-10],[5,10,10]),
                        ("behind_rear",[7,-9,-9],[8,9,9])])
    s=p.project(section_mode="full")["section"]
    assert s["plane_x_mm"]==0
    points={(abs(x),abs(y)) for path in s["visible"] for x,y in path}
    assert (10,10) in points and (4,4) in points
    assert not any(x in (2,7,9) for x,y in points)
    assert all(abs(y)<=4 and abs(x)<=4 for path in s["hatch"] for x,y in path)
    assert not s["hidden"]


def test_unintersected_plane_does_not_invent_a_section(tmp_path):
    p=_blocks(tmp_path,[("before",[-9,-4,0],[-2,4,10]),("after",[2,-4,0],[9,4,10])])
    assert p.project(section_mode="full")["section"] is None
    assert p.project(section_mode="half")["section"] is None


def test_eccentric_parallel_shafts_use_recipe_order_not_bom_or_envelope(tmp_path):
    p=_blocks(tmp_path,[("main_shaft",[-14,-4,0],[-6,4,40]),
                        ("output_spindle",[15,6,1],[23,14,37])])
    p.spec={name:dict(name=name,operation="tube",position=[x,y,0],rotation=[0,0,0],
                      parameters=dict(outer_radius=4,inner_radius=1,height=40))
            for name,x,y in [("output_spindle",19,10),("main_shaft",-10,0)]}
    assert p.project(section_mode="full")["axis_mm"]==[19,10]
    s=p.project(section_mode="half")["section"]
    assert (s["plane_x_mm"],s["axis_y_mm"])==(19,10)
    assert p.project("main_shaft",section_mode="half")["axis_mm"]==[-10,0]


def test_choose_parallel_axis_and_rotate_all_views_about_it(tmp_path):
    p=_blocks(tmp_path,[("drive_shaft",[-6,-2,30],[-2,2,45]),
                        ("output_spindle",[14,8,20],[20,12,50])])
    p.spec={name:dict(name=name,operation="tube",position=[x,y,z],
                      parameters=dict(outer_radius=2,inner_radius=1,height=15))
            for name,x,y,z in [("drive_shaft",-4,0,30),("output_spindle",17,10,20)]}
    default=p.project(section_mode="full")
    assert default["axis_mm"]==[-4,0]
    v=p.project(section_mode="half",section_axis=1,section_angle=90)
    assert v["axis_mm"]==[17,10]
    assert v["section"]["section_axis"]==1
    assert v["section"]["plane_x_mm"]==17
    assert v["section_normal_xyz"]==[0,-1,0]
    assert v["section_up_xyz"]==[1,0,0]
    assert v["bounds_mm"]==[[15,-13,20],[29,13,50]]
    assert v["front"]["bounds"]==[20,-13,50,13]
    assert v["top"]["bounds"]==[20,15,50,29]
    assert v["end"]["bounds"]==[-29,-13,-15,13]
    levels=[y for line in v["section"]["hatch"] for x,y in line]
    assert (min(levels),max(levels))==pytest.approx((7,10))
    assert p.project(section_mode="half",section_axis=1,section_angle=-270)==v
    assert p.project(section_mode="full")==default
    with pytest.raises(ValueError):
        p.project(section_mode="full",section_axis=2)


def test_degrees_follow_viewer_camera_and_reveal_the_correct_side(tmp_path):
    p=_blocks(tmp_path,[("cut",[-2,-2,0],[2,2,4]),
                        ("north",[-1,5,12],[1,8,16]),("south",[-1,-8,20],[1,-5,26])])
    v=p.project(section_mode="full",section_angle=90)
    assert max(z for path in v["section"]["visible"] for z,y in path)==26
    assert not any(12<=z<=16 for path in v["section"]["visible"] for z,y in path)
    v=p.project(section_mode="full",section_angle=-90)
    assert v["section_angle"]==270
    assert max(z for path in v["section"]["visible"] for z,y in path)==16


def test_reversed_intake_rotates_both_look_and_horizontal_directions(tmp_path):
    p=_blocks(tmp_path,[("cut",[-1,-3,3],[1,3,5]),("left",[-9,-1,8],[-7,1,10]),
                        ("right",[7,-1,15],[9,1,20])])
    p.inlet_right=True
    v=p.project(section_mode="full")
    assert v["section_normal_xyz"]==[-1,0,0]
    assert v["section_up_xyz"]==[0,1,0]
    assert {z for path in v["section"]["visible"] for z,y in path}=={13,15,18,20}
    quarter=p.project(section_mode="full",section_angle=90)
    assert quarter["section_normal_xyz"]==[0,-1,0]
    assert quarter["section_up_xyz"]==[-1,0,0]
    oblique=p.project(section_mode="half",section_angle=37)
    c,s=np.cos(np.deg2rad(37)),np.sin(np.deg2rad(37))
    assert oblique["section_normal_xyz"]==pytest.approx([-c,-s,0])
    assert oblique["section_up_xyz"]==pytest.approx([-s,c,0])
    assert np.cross(oblique["section_normal_xyz"],oblique["section_up_xyz"])==pytest.approx([0,0,-1])


def test_rotated_analytic_bores_and_offset_datum(tmp_path):
    cut=dict(operation="cylinder",position=[6,0,-1],parameters=dict(radius=1,height=8))
    item=dict(name="flange",operation="tube",position=[14,8,10],cuts=[cut],
              parameters=dict(outer_radius=10,inner_radius=3,height=6))
    row=dict(name="flange",group="flange",bounds_mm=[[4,-2,10],[24,18,16]])
    p=DrawingProjector(_receipt(tmp_path,[row],[item]))
    zero=p.project(section_mode="full")
    v=p.project(section_mode="full",section_angle=450)
    assert v["axis_mm"]==[14,8]
    assert v["section_angle"]==90
    assert v["end"]["circles"][-1]==[-14,14,1]
    assert len(v["section"]["visible"])>len(zero["section"]["visible"])
    oblique=p.project(section_mode="full",section_angle=45)
    assert oblique["section_normal_xyz"]==pytest.approx([2**-.5,-2**-.5,0])
    assert oblique["end"]["circles"][-1]==pytest.approx([-14-6*2**-.5,8+6*2**-.5,1])
    assert p.project(section_mode="full")==zero


@pytest.mark.parametrize("params",[
    dict(section_axis=-1),dict(section_axis=1.2),dict(section_axis=True),dict(section_axis=1),
    dict(section_angle=float("inf")),dict(section_angle=float("nan")),dict(section_angle="90"),
    dict(section_angle=True)])
def test_section_selector_validation(tmp_path,params):
    p=DrawingProjector(_tube(tmp_path))
    with pytest.raises(ValueError):
        p.project(section_mode="half",**params)


def test_single_offset_mesh_uses_its_own_plane(tmp_path):
    p=_blocks(tmp_path,[("housing",[12,6,40],[28,14,53])])
    s=p.project("housing",section_mode="half")["section"]
    assert s["axis_mm"]==[20,10]
    assert s["hatch"] and all(y<=10 for line in s["hatch"] for z,y in line)
