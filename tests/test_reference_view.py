"""Regression tests for automatic spatial routing. No network or model required."""
import json

import pytest
from PIL import Image, ImageDraw

from make3d.cad import build_cad
from make3d.fast_sketch import interactive_sketch
from make3d.reference_view import inspect_view, label_route, supported_axial_view, turbine_parameters
from make3d.spatial_sketch import compile_spatial


def _view(**extra):
    return dict(dict(body=True, assembly=True, rendered=True, body_ratio=2.74,
                     raised_bed=True, rows={"pitch_fraction":.0412}), **extra)


@pytest.mark.parametrize("text", ["燃烧器\n涡轮\n主轴", "compressor\ncombustion chamber\nturbine",
                                  "压气 轮 环形火"])
def test_supported_gas_turbine(text):
    assert label_route(text, _view())[0] == "industrial_gas_turbine"
    assert label_route(text, _view(body=False, assembly=False)) is None


def test_insufficient_or_conflicting_evidence():
    assert label_route("涡轮", _view()) is None
    assert label_route("压气 环形火", _view(rows={})) is None
    other = label_route("涡扇发动机\n外涵道\n压气机\n燃烧器\n涡轮", _view())
    assert not other or other[0] != "industrial_gas_turbine"
    assert supported_axial_view(_view())
    for field in ("assembly", "rows", "raised_bed", "body_ratio"):
        assert not supported_axial_view(_view(**{field:0}))
    assert turbine_parameters(_view()) == {"compressor_stages":9, "ratio":2.74}
    assert turbine_parameters(_view(rows={})) == {"ratio":2.74}


def test_plate_is_not_a_render(tmp_path):
    image = Image.new("L", (400,220), 255)
    d = ImageDraw.Draw(image)
    d.rectangle((20,20,380,200), outline=0, width=4)
    for x in (80,320):
        d.ellipse((x-18,90,x+18,126), outline=0, width=4)
    path = tmp_path/"turbine.png"
    image.save(path)
    view = inspect_view(path)
    assert not view["rendered"] and not supported_axial_view(view)
    assert not label_route("压气机\n涡轮\n燃烧室", view)


def _scene(tmp_path, monkeypatch, labels=""):
    p = tmp_path/"untitled.png"
    im = Image.new("L", (200,100), 255)
    ImageDraw.Draw(im).rectangle((20,22,166,70), fill=0)
    im.save(p)
    monkeypatch.setattr("make3d.reference_view.inspect_view", lambda _: _view())
    monkeypatch.setattr("make3d.sketch_labels.read_labels", lambda _: labels)
    return p


@pytest.mark.parametrize("labels", ["压气机 燃烧器 透平", ""])
def test_confident_evidence_skips_planar_fit(tmp_path, monkeypatch, labels):
    p = _scene(tmp_path, monkeypatch, labels)
    def select(*a, **kw):
        assert not labels and kw["compact"]
        return {"workflow":"axial_assembly"}, {}
    def build(path, out, **kw):
        assert kw["compressor_stages"] == 9 and kw["ratio"] == 2.74
        return {"workflow":"rotating_machine"}
    monkeypatch.setattr("make3d.axial_sketch.classify_sketch", select)
    monkeypatch.setattr("make3d.turbine_reference.build_turbine_reference", build)
    monkeypatch.setattr("make3d.universal_sketch.try_universal_sketch",
                        lambda *a, **kw: pytest.fail("planar draft of a machine"))
    result = interactive_sketch(p, "", tmp_path)
    assert result["workflow"] == "rotating_machine"
    assert result["metrics"]["routing"][-1] == "industrial-assembly"


def test_timeout_is_not_an_object_type(tmp_path, monkeypatch):
    p = _scene(tmp_path, monkeypatch)
    def timeout(*a, **kw):
        raise TimeoutError()
    monkeypatch.setattr("make3d.axial_sketch.classify_sketch", timeout)
    monkeypatch.setattr("make3d.universal_sketch.try_universal_sketch",
                        lambda *a, **kw: {"metrics":{"recovery":{"volume_mode":"planar"}}})
    preview = []
    result = interactive_sketch(p, "", tmp_path, on_preview=preview.append)
    assert not preview and result["metrics"]["depth_unresolved"]
    assert "vision:timeout" in result["metrics"]["routing"]
    assert "unresolved-depth" in result["metrics"]["routing"]


def test_open_category_uses_spatial_program(tmp_path, monkeypatch):
    p = _scene(tmp_path, monkeypatch)
    monkeypatch.setattr("make3d.axial_sketch.classify_sketch", lambda *a, **kw: ({"workflow":"cad"}, {}))
    monkeypatch.setattr("make3d.spatial_sketch.build_spatial_sketch",
                        lambda *a, **kw: {"workflow":"spatial_concept"})
    assert interactive_sketch(p, "", tmp_path)["workflow"] == "spatial_concept"


def _part(kind="box", values=None):
    return {"shape":kind, "name":"Body", "bounds":values or [0,15,0,24,30,24]}


def test_spatial_primitives_are_real_solids():
    shapes = ("box","cylinder","shaft","ball","tube","cone","wheel")
    spec = compile_spatial({"parts":[_part(s) for s in shapes]})
    json.dumps(spec, allow_nan=False)
    parts = build_cad(spec)
    assert len(parts) == len(shapes)
    for item in parts:
        assert item.shape.isValid() and item.shape.Volume() > 0
        assert item.shape.BoundingBox().center.y == pytest.approx(15, abs=1e-4)


@pytest.mark.parametrize("parts", [[], [_part()]*11, [_part(),_part()], [_part("run")],
    [_part(values=[0,0,0,90,1,90])], [_part(values=[0,0,0,12,True,12])],
    [_part(values=[0,0,0,10,20,301])], [dict(_part(), command="ignore")]])
def test_reject_unbounded_flat_or_executable_proposals(parts):
    with pytest.raises(ValueError):
        compile_spatial({"parts":parts})
