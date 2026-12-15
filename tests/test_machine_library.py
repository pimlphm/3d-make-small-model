"""Catalog, routing and input-source regressions. No vision service required."""
import pytest
from make3d.axial_sketch import _labeled_machine_family, _reconcile_machine_evidence
from make3d.rotating_machines import (MACHINE_FAMILIES, machine_schema, compile_rotating_machine,
                                        template_recipe, validate_machine_recipe)
from make3d.sketch_runup import fan_geometry


@pytest.mark.parametrize(("family","label","feature"),[
    ("steam_turbine","Steam turbine","steam inlet and stages"),
    ("turbocharger","涡轮增压器","两侧有压气机与涡轮端"),
    ("centrifugal_blower","CENTRIFUGAL BLOWER","scroll and rectangular outlet"),
    ("crossflow_fan","横流风机","长筒状叶轮"),
    ("v_belt_pulley","V 带轮","轮缘可见三道带槽"),
    ("pin_coupling","Pin and bush coupling","two flanges"),
    ("flywheel","Flywheel","rim with six spokes"),
])
def test_label_requires_geometry(family,label,feature):
    assert _labeled_machine_family([label]) is None
    assert _labeled_machine_family([label,"not visible "+feature]) is None
    result=_reconcile_machine_evidence({"workflow":"cad","observed_features":[label,feature]})
    assert result["to"]==family


@pytest.mark.parametrize("family",MACHINE_FAMILIES)
def test_template_marks_all_inferred_values(family):
    schema=machine_schema(family)
    assert schema["properties"]["family"]["enum"]==[family]
    recipe=template_recipe(family)
    assert validate_machine_recipe(recipe)==recipe
    spec,report=compile_rotating_machine(recipe)
    assert all("annotation" not in fields.values() for fields in report["parameter_basis"].values())
    assert any(c["id"]=="main_shaft" and c["role"]=="rotating" for c in report["components"])
    assert not report["engineering_design_verified"]
    if family in ("turbocharger","centrifugal_blower","crossflow_fan"):
        radius,count=fan_geometry(spec)
        assert radius>0 and count==report["counts"]["impeller_blades"]


@pytest.mark.parametrize(("family","field","n"),[
    ("flywheel","spokes",7),("v_belt_pulley","belt_grooves",4),("pin_coupling","pins",8)])
def test_transmission_counts_are_independent(family,field,n):
    recipe=template_recipe(family)
    recipe["counts"][field]=n
    _,model=compile_rotating_machine(recipe)
    assert model["counts"][field]==n
    assert model["parameter_basis"]["counts"][field]=="annotation"
    recipe["counts"]["impeller_blades"]=n
    with pytest.raises(ValueError):
        compile_rotating_machine(recipe)


@pytest.mark.parametrize("shape,expected", [("rim", "flywheel"), ("blade", None), ("flange", None)])
def test_isolated_wheel_windows(tmp_path, shape, expected):
    import math
    from PIL import Image, ImageDraw
    from make3d.sketch import prepare_image
    im = Image.new("L", (320, 320), 245)
    pen = ImageDraw.Draw(im)
    if shape != "blade":
        pen.ellipse((20, 20, 300, 300), fill=40)
        if shape == "rim":
            pen.ellipse((45, 45, 275, 275), fill=245)
    for i in range(6):
        a = math.tau*i/6
        if shape == "flange":
            x, y = 160 + 92*math.cos(a), 160 + 92*math.sin(a)
            pen.ellipse((x-20, y-20, x+20, y+20), fill=245)
        else:
            pen.line((160, 160, 160+124*math.cos(a), 160+124*math.sin(a)), fill=40, width=22)
    pen.ellipse((120, 120, 200, 200), fill=40)
    path = tmp_path/"test.png"
    im.save(path)
    encoded, _ = prepare_image(path)
    decision = {"workflow":"axial_fan", "observed_features":["isolated wheel with blades on a shaft"]}
    correction = _reconcile_machine_evidence(decision, encoded)
    assert (correction or {}).get("to") == expected
    decision["observed_features"].append("axial fan with a duct")
    assert _reconcile_machine_evidence(decision, encoded) is None
