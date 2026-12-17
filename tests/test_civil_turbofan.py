"""Large internal example uses bounded CAD sections and separate identifiers."""
from collections import Counter
import json
import pytest
from make3d.cad import MAX_PARTS, MAX_SOLIDS, ARRAY_OPERATIONS, validate_cad
from make3d.civil_turbofan import civil_layout, _design_key
from make3d.inspection_batch import pack


def test_engine_is_not_a_blade_list():
    spec, blocks, labels, details = civil_layout()
    assert len(labels) == len(spec["parts"]) == len(details) > 250
    assert len({x["module"] for x in labels}) == 10
    kinds = Counter()
    names = set()
    mapping = set()
    for obj,entry in zip(spec["parts"],labels):
        count = obj["parameters"]["count"] if obj["operation"] in ARRAY_OPERATIONS else 1
        assert entry["qty"] == count
        # Canonical CAD validation turns integer dimensions into floats. Require the
        # *same partition* by geometry before and after that representation change.
        mapping.add((entry["part_no"], _design_key(obj)))
        assert entry["part_no"] == details[entry["id"]]["part_no"]
        assert entry["id"] == obj["name"]
        assert entry["title"] and entry["module"]
        if entry["role"] == "rotating":
            assert entry["spool"] in {"main_shaft","high_pressure_shaft"}
        kinds[entry["kind"]] += count
        names.update(obj["name"]+("_%03d"%i if count>1 else "") for i in range(count))
    assert len(names)==sum(kinds.values())==4541
    assert kinds["blade"]+kinds["vane"]==2350
    assert kinds["bearing"]==116 and kinds["frame"]==45
    assert kinds["structure"]>200 and kinds["seal"]>20
    assert len(mapping)==len({raw for raw,_ in mapping})==len({validated for _,validated in mapping})==154
    assert [p["part_no"] for p in civil_layout()[2]]==[p["part_no"] for p in labels]
    assert details["fan_case_joint_head_washer"]["part_no"]==details["fan_case_joint_nut_washer"]["part_no"]
    assert details["fan_case_joint_nuts"]["part_no"]!=details["fan_case_joint_bolts"]["part_no"]
    assert details["hpt_02_rotor"]["spool"]=="high_pressure_shaft"
    assert details["lpt_01_rotor"]["spool"]=="main_shaft"
    assert details["hpt_02_stator"]["spool"] is None
    assert all(len(b["parts"])<=MAX_PARTS and sum(p["parameters"].get("count",1) for p in b["parts"])<=MAX_SOLIDS for b in blocks)
    with pytest.raises(ValueError):
        validate_cad(spec)


def test_bom_coverage_index(tmp_path):
    from zipfile import ZipFile
    parts=[]
    bom=[]
    for i in range(2):
        n = "ring_"+str(i)
        parts.append(dict(name=n,operation="tube",parameters=dict(inner_radius=4,outer_radius=12,height=8),
                          position=[0,0,12*i],rotation=[0,0,0]))
        bom.append(dict(name=n,group=n,operation="tube",volume_mm3=3217,module="支承",kind="bearing",
                        part_no="CT-ONE",bounds_mm=[[-12,-12,12*i],[12,12,12*i+8]]))
    source=tmp_path/"bom.json"
    source.write_text(json.dumps(dict(units="mm",parts=bom)),"utf8")
    job=dict(spec=dict(name="shaft",parts=parts),files=dict(bom=str(source)))
    index=pack(job,tmp_path)
    with ZipFile(tmp_path/index["file"]) as archive:
        data=json.loads(archive.read("Coverage.json"))
        assert data["instances"] == data["drawings"] == 2
        assert data["designs"] == 1 and data["families"] == 2
        assert data["steps"] == 0 and data["modules"] == {"支承":2}
        assert "装配实例" in archive.read("Occurrences.csv").decode("utf-8-sig")
        assert all(not row["blade"] for row in json.loads(archive.read("index.json")))
