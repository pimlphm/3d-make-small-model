"""Exercise per-instance QC, revisions, boundary decisions and report traceability."""
import csv
import json
from zipfile import ZipFile
import pytest
from make3d.engineering_drawing import drawing
from make3d.inspection import inspect_sheet, _apply
from make3d.inspection_batch import pack


def receipt(tmp):
    items = []
    spec = []
    for i in range(2):
        name = f"ring_{i}"
        items.append(dict(name=name, group=name, operation="tube", volume_mm3=3000,
                          bounds_mm=[[-9,-9,20*i],[9,9,20*i+14]]))
        spec.append(dict(name=name, operation="tube", parameters=dict(outer_radius=9,inner_radius=4,height=14),
                         position=[0,0,20*i], rotation=[0,0,0]))
    bom = tmp/"bom.json"
    bom.write_text(json.dumps(dict(units="mm", parts=items)), encoding="utf8")
    return dict(spec=dict(name="rings",parts=spec), files=dict(bom=str(bom)))


def test_isolation_limits_and_immutable_reports(tmp_path):
    r = receipt(tmp_path)
    m,d = drawing(r, tmp_path, node="ring_0")
    s,a = inspect_sheet(m,d,{})
    edits = [dict(id=1,actual=12,lower=12,upper=13,nominal=100,status="不合格"),
             dict(id=2,actual=10.01,lower=9,upper=10),dict(id=3,actual=1),
             dict(id=len(m["anchors"])+1,verdict="合格",remark="=test")]
    body = dict(action="save",version=s["version"],edits=edits,operator="A",lot="B",
                add=dict(ax=210,ay=150,label="核定轴肩"))
    saved,b = inspect_sheet(m,d,body)
    assert a!=b and (a/"record.json").is_file() and (b/"report.xlsx").is_file()
    assert [x["status"] for x in saved["features"][:3]]==["合格","不合格","待核定"]
    assert saved["features"][0]["nominal"] == s["features"][0]["nominal"]
    assert saved["features"][-1]["kind"]=="manual"
    assert "'=test" in (b/"report.csv").read_text("utf-8-sig")
    assert inspect_sheet(m,d,{})[0] == saved
    with pytest.raises(ValueError, match="已更新"):
        inspect_sheet(m,d,body)
    for node,options in [("ring_1",None),("ring_0",{"material":"new"})]:
        other,out = drawing(r,tmp_path,node=node,options=options)
        fresh,_ = inspect_sheet(other,out,{})
        assert fresh["revision"] != saved["revision"]
        assert fresh["features"][0]["actual"] is None and fresh["operator"]==""
    summary = pack(r,tmp_path)
    with ZipFile(tmp_path/summary["file"]) as z:
        assert z.testzip() is None
        entries = json.loads(z.read("index.json"))
        assert len(entries)==2 and len({e["code"] for e in entries})==2
        assert entries[0]["version"]==saved["version"]
        assert all(e["qty"]==1 and z.read(e["qc_dxf"])!=z.read(e["dxf"]) for e in entries)
        assert len(list(csv.reader(z.read("Inspection.csv").decode("utf-8-sig").splitlines())))==summary["features"]+1


@pytest.mark.parametrize("edit", [dict(id=0),dict(id=1,actual=float("nan")),dict(id=2,lower=2,upper=1),
                                  dict(id=1,actual=True),dict(id=1,x=-1,y=60),dict(id=3,actual=-1)])
def test_reject_invalid_edits(tmp_path, edit):
    m,d = drawing(receipt(tmp_path),tmp_path,node="ring_1")
    first,_ = inspect_sheet(m,d,{})
    with pytest.raises(ValueError):
        inspect_sheet(m,d,dict(version=first["version"],action="save",edits=[edit]))
    assert inspect_sheet(m,d,{})[0]==first


def test_signed_angles_and_upper_boundary():
    f = dict(id=1,kind="dimension",unit="°")
    _apply(f,dict(lower=-13,upper=-12,actual=-12))
    assert f["status"]=="合格"
    _apply(f,dict(actual=None))
    assert f["status"]=="待检"
    _apply(f,dict(actual=-12,lower=None))
    assert f["status"]=="待核定"
