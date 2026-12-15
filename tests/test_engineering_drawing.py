"""Round-trip CAD and native dimensional semantics for the drawing endpoint."""
import json
import xml.etree.ElementTree as ET
import ezdxf
import pytest

from make3d.engineering_drawing import drawing


def source(tmp):
    path=tmp/"bom.json"
    path.write_text(json.dumps({"units":"mm","parts":[
        {"name":"main_shaft","group":"main_shaft","operation":"tube",
         "bounds_mm":[[-15,-15,0],[15,15,162.375]],"volume_mm3":95000}]}))
    return {"spec":{"name":"shaft","parts":[{"name":"main_shaft","operation":"tube",
            "parameters":{"outer_radius":15,"inner_radius":4,"height":162.375},
            "position":[0,0,0],"rotation":[0,0,0]}]},
            "files":{"bom":str(path)},"machine":{"family":"stepped_shaft","family_label":"阶梯轴",
                                               "scale_status":"dxf-units"}}


def test_dimension_entity_scaling_and_projection(tmp_path):
    receipt=source(tmp_path)
    meta,dest=drawing(receipt,tmp_path)
    doc=ezdxf.readfile(dest/"sheet.dxf")
    assert not doc.audit().errors and doc.units==4
    m=doc.modelspace()
    assert len(m.query("CIRCLE"))>=2 and len(m.query("TEXT"))>10
    assert len(m.query("IMAGE"))==0
    dims=list(m.query("DIMENSION"))
    assert all(e.dxf.layer=="DIM" and e.dxf.geometry for e in dims)
    assert [e.get_measurement() for e in dims]==pytest.approx(meta["dimensions_mm"])
    assert dims[0].get_measurement()==pytest.approx(162.375)
    assert min(meta["dimensions_mm"])==pytest.approx(8.)
    assert ET.parse(dest/"sheet.svg").getroot().get("viewBox")=="0 0 420 297"


def test_drawing_revision_and_section(tmp_path):
    receipt=source(tmp_path)
    original,path=drawing(receipt,tmp_path)
    data=(path/"sheet.dxf").read_bytes()
    alt,p=drawing(receipt,tmp_path,group="main_shaft",section=True,
                  options={"material":"待核材料","title":"轮毂 & 轴"})
    assert p!=path and alt["node"]=="main_shaft"
    assert "待核材料" in (p/"sheet.dxf").read_text("utf8")
    assert "轮毂 &amp; 轴" in (p/"sheet.svg").read_text("utf8")
    assert data==(path/"sheet.dxf").read_bytes()
    assert drawing(receipt,tmp_path)==(original,path)
    with pytest.raises(ValueError):
        drawing(receipt,tmp_path,group="../bad")
    with pytest.raises(ValueError):
        drawing(receipt,tmp_path,options={"notes":["test"]})
