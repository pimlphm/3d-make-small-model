"""One sheet per BOM instance with measurable, correctly anchored dimensions."""
import json
import xml.etree.ElementTree as ET

import ezdxf
import numpy as np
import pytest

from make3d.drawing_sheet import LAYERS, default_notes, num
from make3d.drawing_views import DrawingProjector
from make3d.engineering_drawing import drawing


def _pair(tmp_path):
    # Two equal plates installed at right angles. Use preloaded mesh data to
    # ensure that drawing() reuses the supplied projector instead of reloading.
    parts=[]
    geometry={}
    for i, (x,y) in enumerate(((12,5),(5,12))):
        name=f"plates_{i:03d}"
        z=1.1
        x0=15*i
        parts.append(dict(name=name,group="plates",volume_mm3=x*y*z,
                          bounds_mm=[[x0,0,0],[x0+x,y,z]]))
        vertices=np.array([(0,0,0),(x,0,0),(x,y,0),(0,y,0),
                           (0,0,z),(x,0,z),(x,y,z),(0,y,z)]) + [x0,0,0]
        faces=np.array([(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
                        (1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7)])
        geometry[name]=(vertices,faces)
    bom=tmp_path/"bom.json"
    bom.write_text(json.dumps(dict(units="mm",parts=parts)),encoding="utf8")
    receipt={"files":{"bom":str(bom)},"spec":{"name":"pair","parts":[
        {"name":"plates","operation":"box","parameters":{"size":[12,5,1.1]}}]}}
    projector=DrawingProjector(receipt)
    projector.geometry=geometry
    return receipt,projector


def _audit(sheet,dest):
    doc=ezdxf.readfile(dest/"sheet.dxf")
    assert not doc.audit().errors
    dims=doc.modelspace().query("DIMENSION")
    assert [d.get_measurement() for d in dims]==pytest.approx(sheet["dimensions_mm"])
    svg=ET.parse(dest/"sheet.svg").getroot()
    labels=[t for t in svg.iter("{http://www.w3.org/2000/svg}text") if t.get("fill")==LAYERS["DIM"][3]]
    assert len(dims)==len(labels)==len(sheet["anchors"])>=3
    for t,a,value in zip(labels,sheet["anchors"],sheet["dimensions_mm"]):
        assert 0<a["x"]<420 and 0<a["y"]<297
        assert a["x"]==float(t.get("x")) and a["y"]==float(t.get("y"))
        assert a["vertical"] is bool(t.get("transform"))
        assert a["diameter"] is t.text.startswith("Ø")
        assert t.text.lstrip("Ø")==num(value)
        assert a["label"]


def test_instance_selection_numbering_and_cached_sheet(tmp_path):
    receipt,projector=_pair(tmp_path)
    sheets=[]
    for selection in ({},{"group":"plates"},{"node":"plates_001"},{"node":"plates_000"},
                      {"node":"plates_001","section":True}):
        m,dest=drawing(receipt,tmp_path,projector=projector,**selection)
        _audit(m,dest)
        assert m["instance"]==("node" in selection)
        assert m["qty"]==(2 if "group" in selection else 1)
        assert m["parts"]==[dict(group="plates",label="plates",qty=2)]
        if "node" in selection:
            assert m["node"]==selection["node"] and m["group"]=="plates"
            assert m["node"] in (dest/"sheet.svg").read_text(encoding="utf8")
            assert m["bom_index"]==int(m["node"][-3:])+1
        sheets.append((m,dest))
    assert len({m["code"] for m,_ in sheets})==5
    assert len({p for _,p in sheets})==5
    assert sheets[2][0]["code"].endswith("-P0002")
    assert sheets[2][0]["dimensions_mm"][:3]==pytest.approx([1.1,12,5])
    assert sheets[3][0]["dimensions_mm"][:3]==pytest.approx([1.1,5,12])
    assert sheets[1][0]["dimensions_mm"]==sheets[3][0]["dimensions_mm"]
    # A subsequent cache hit requires no mesh or projector.
    assert drawing(receipt,tmp_path,node="plates_001",group="plates")==sheets[2]


def test_bad_instance_and_foreign_projector(tmp_path):
    receipt,projector=_pair(tmp_path)
    for kwargs in ({"node":"missing"},{"node":1},{"node":"plates_001","group":"wrong"}):
        with pytest.raises(ValueError):
            drawing(receipt,tmp_path,projector=projector,**kwargs)
    other=tmp_path/"other"
    other.mkdir()
    with pytest.raises(ValueError):
        drawing(receipt,tmp_path,node="plates_000",projector=_pair(other)[1])


@pytest.mark.parametrize("operation,parameters,rotation,expected,forbidden",[
    ("bolt_row",dict(radius=2,grip=10),[0,0,0],"杆部直径","外径"),
    ("nut_row",dict(radius=2),[0,0,0],"名义孔径","外径"),
    ("tube",dict(outer_radius=6,inner_radius=2,height=15),[0,90,0],"局部轴向长度","Ø5"),
])
def test_feature_labels_do_not_confuse_envelope_and_diameter(
        tmp_path,operation,parameters,rotation,expected,forbidden):
    receipt,projector=_pair(tmp_path)
    receipt["spec"]["parts"][0].update(operation=operation,parameters=parameters,rotation=rotation)
    sheet,dest=drawing(receipt,tmp_path,node="plates_000",projector=projector)
    svg=(dest/"sheet.svg").read_text(encoding="utf8")
    assert expected in svg and forbidden not in svg
    assert all(not a["diameter"] for a in sheet["anchors"])
    if operation=="tube":
        assert sheet["anchors"][0]["label"]=="Z 向包络"


def test_true_diameter_anchors(tmp_path):
    bom=tmp_path/"bom.json"
    bom.write_text(json.dumps(dict(units="mm",parts=[dict(name="ring",group="ring",
                        bounds_mm=[[-20,-20,0],[20,20,12]],volume_mm3=14600)])))
    receipt={"files":{"bom":str(bom)},"spec":{"name":"ring","parts":[
        dict(name="ring",operation="tube",position=[0,0,0],
             parameters=dict(height=12,outer_radius=20,inner_radius=5))]}}
    sheet,dest=drawing(receipt,tmp_path,node="ring")
    _audit(sheet,dest)
    assert {"外径","内径"}<={a["label"] for a in sheet["anchors"] if a["diameter"]}


def test_hole_pattern_defaults_and_edited_notes(tmp_path):
    receipt,projector=_pair(tmp_path)
    receipt["spec"]["parts"][0]["cuts"]=[{
        "operation":"cylinder_row",
        "parameters":{"count":6,"orbit_radius":2,"radius":.15,"height":88},
    }]
    m,dest=drawing(receipt,tmp_path,node="plates_000",projector=projector)
    notes=m["defaults"]["notes"]
    assert "6 × Ø0.3 mm" in notes[1] and "分度圆 Ø4 mm" in notes[1]
    assert "88" not in notes[1]
    new=["人工核定第 "+str(i)+" 项" for i in range(1,5)]
    edited,other=drawing(receipt,tmp_path,node="plates_000",projector=projector,
                         options={"notes":new,"title":"核定试件"})
    assert other!=dest and m["code"]==edited["code"]
    assert edited["options"]["notes"]==new and edited["defaults"]["notes"]==notes
    svg=(other/"sheet.svg").read_text(encoding="utf8")
    assert all(s in svg for s in ["核定试件","plates_000",*new])
    assert notes[1] not in svg


@pytest.mark.parametrize("name,op,expected",[
    ("motor_bolts","bolt_row","夹持段长 20 mm，六角对边 6.409 mm"),
    ("motor_nuts","nut_row","公称孔径 Ø4 mm，六角对边 6.409 mm"),
    ("rear_bearing_rollers","cylinder_row","公称直径 Ø4 mm，长度 15 mm"),
    ("front_bearing_inner_race","tube","滚道"),
    ("flywheel_spoke_01","profile_extrude","曲率"),
    ("driving_hub_key","box","平键"),
    ("steam_01_blades","airfoil_blade_row","STEP"),
    ("diffuser_vane_01","extrude","弯曲方向"),
    ("coupling_bush","tube","柱销中心线"),
    ("stator_winding","cylinder_row","绝缘间隙"),
])
def test_specific_part_notes(name,op,expected):
    spec=dict(name=name,operation=op,parameters=dict(radius=2,height=15,grip=20))
    notes=default_notes({"spec":{"parts":[spec]}},name)
    assert len(notes)==4 and expected in notes[0]
