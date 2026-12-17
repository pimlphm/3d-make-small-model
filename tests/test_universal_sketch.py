"""Local fallback driven by input geometry, with drawings generated on demand."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from make3d.universal_sketch import infer_universal_sketch, try_universal_sketch


def _input(tmp_path, draw, *, bg="white", fg="black", mode="RGB", name="sketch.png"):
    image = Image.new(mode, (640, 460), bg)
    draw(ImageDraw.Draw(image), fg)
    path = tmp_path / name
    image.save(path)
    return path


def _joint(pen, ink):
    pen.line([(76,137), (76,79), (560,79), (560,340), (76,340), (76,192)], fill=ink, width=6)
    pen.ellipse((125,130,181,186), outline=ink, width=6)
    pen.ellipse((382,186,444,248), outline=ink, width=6)


@pytest.mark.parametrize("options", [{}, {"bg": "#1e2231", "fg": "#fcfecd"},
                                     {"bg": "#dddddd", "fg": "#c6c6c6"},
                                     {"bg": (0,0,0,0), "fg": "white", "mode": "RGBA"},
                                     {"name": "scan.jpg"}])
def test_polarity_broken_outline_and_holes(tmp_path, options):
    path = _input(tmp_path, _joint, **options)
    spec = infer_universal_sketch(path)
    assert len(spec["parts"]) == 1
    params = spec["parts"][0]["parameters"]
    assert len(params["outer"]) == 4
    assert len(params["holes"]) == 2
    assert all(hole[0]["kind"] == "circle" for hole in params["holes"])
    x1, x2 = sorted(hole[0]["center"][0] for hole in params["holes"])
    assert x2 - x1 == pytest.approx(260 / 485 * 100, abs=.8)
    assert any("缺口" in a for a in spec["assumptions"])


def test_blank_and_scanner_noise_are_not_geometry(tmp_path):
    path = _input(tmp_path, lambda *_: None)
    assert try_universal_sketch(path, tmp_path / "out") is None
    assert not (tmp_path / "out").exists()
    noise = np.random.default_rng(2).normal(175, 2.8, (320, 480))
    Image.fromarray(noise.astype(np.uint8)).save(path)
    assert infer_universal_sketch(path) is None


def test_open_trace_preserves_bends_instead_of_inventing_an_enclosure(tmp_path):
    def draw(pen, ink):
        pen.line([(73,84), (186,152), (373,88), (457,246), (427,379), (347,312)], fill=ink, width=3)

    spec = infer_universal_sketch(_input(tmp_path, draw))
    assert len(spec["parts"]) == 1
    part = spec["parts"][0]
    assert part["name"].startswith("strip_")
    assert not part["parameters"]["holes"]
    assert len(part["parameters"]["outer"]) >= 10


def test_tilted_solid_keeps_reentrant_edges_and_slot(tmp_path):
    def draw(pen, ink):
        pen.polygon([(71,65), (538,60), (531,330), (420,325), (401,244), (276,298), (114,330)], fill=ink)
        pen.ellipse((142,96,222,176), fill="white")
        pen.rectangle((320,110,482,184), fill="white")

    spec = infer_universal_sketch(_input(tmp_path, draw))
    params = spec["parts"][0]["parameters"]
    assert sorted(len(hole) for hole in params["holes"]) == [1, 4]
    assert len(params["outer"]) >= 7


def test_nested_land_and_crossing_stroke_add_separate_solids(tmp_path):
    def draw(pen, ink):
        pen.ellipse((60,30,470,440), outline=ink, width=6)
        pen.ellipse((170,140,360,330), outline=ink, width=5)
        pen.ellipse((214,184,316,286), outline=ink, width=4)

    body, land = infer_universal_sketch(_input(tmp_path, draw))["parts"]
    assert land["name"].startswith("boss_")
    assert land["position"][2] == body["parameters"]["height"]
    bore1, bore2 = (item["parameters"]["holes"][0][0] for item in (body, land))
    assert bore1["radius"] == pytest.approx(bore2["radius"])
    for i in (0, 1):
        assert body["position"][i] + bore1["center"][i] == pytest.approx(
            land["position"][i] + bore2["center"][i], abs=1e-6)

    def divide(pen, ink):
        pen.rectangle((62,80,555,343), outline=ink, width=5)
        pen.line((168,80,485,343), fill=ink, width=5)

    body, rib = infer_universal_sketch(_input(tmp_path, divide))["parts"]
    assert rib["name"].startswith("rib_")
    assert rib["position"][2] == body["parameters"]["height"]


def test_disjoint_solids_keep_positions_and_only_requested_part_draws(tmp_path):
    import cadquery as cq
    import ezdxf
    from make3d.engineering_drawing import drawing

    def draw(pen, ink):
        pen.rectangle((62,80,273,320), outline=ink, width=6)
        pen.rectangle((338,117,598,286), outline=ink, width=6)
        pen.ellipse((126,157,208,239), outline=ink, width=5)

    result = try_universal_sketch(_input(tmp_path, draw), tmp_path / "out")
    assert result["workflow"] == "universal_sketch" and result["concept_only"]
    assert result == json.loads(Path(result["receipt"]).read_bytes())
    assert not list(tmp_path.rglob("*.dxf"))
    parts = result["spec"]["parts"]
    assert len(parts) == 2 and parts[0]["position"][0] < parts[1]["position"][0]
    assert len(cq.importers.importStep(result["files"]["step"]).solids().vals()) == 2
    assert Path(result["files"]["glb"]).read_bytes()[:4] == b"glTF"
    assert len(json.loads(Path(result["files"]["bom"]).read_bytes())["parts"]) == 2
    meta, folder = drawing(result, tmp_path / "out", node=parts[0]["name"])
    assert meta["node"] == parts[0]["name"]
    doc = ezdxf.readfile(folder / "sheet.dxf")
    assert not doc.audit().errors
    assert doc.modelspace().query("CIRCLE")
    assert doc.modelspace().query("DIMENSION")
    assert len(list(tmp_path.rglob("sheet.dxf"))) == 1
