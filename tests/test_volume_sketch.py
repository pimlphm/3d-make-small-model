"""Projected edges must change the solid, without consuming planar holes."""
import json
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from make3d.universal_sketch import infer_universal_sketch, try_universal_sketch


def sketch(tmp_path, kind, *, angle=0, low=False):
    image = Image.new("RGB", (650, 560), "#fdfcf9")
    draw = ImageDraw.Draw(image)
    ink = "#30455b"

    def stroke(pts):
        draw.line(pts, fill=ink, width=5, joint="curve")

    if kind in ("cylinder", "frustum", "waist", "transparent"):
        draw.ellipse((208, 70, 442, 158), outline=ink, width=5)
        r = 172 if kind == "frustum" else 117
        side = [(208, 114), (325-r, 426)]
        if kind == "waist":
            side = [(208, 114), (208, 192), (261, 222), (261, 290), (208, 324), (208, 426)]
        stroke(side)
        stroke([(650-x, y) for x, y in side])
        draw.arc((325-r, 426-r*.38, 325+r, 426+r*.38), 0, 360 if kind == "transparent" else 180,
                 fill=ink, width=5)
    elif kind in ("block", "hexagon"):
        corners = [(67, 180), (232, 74), (529, 145), (529, 353), (364, 459), (67, 388)]
        stroke(corners+[corners[0]])
        if kind == "block":
            for tip in corners[::2]:
                stroke([(364, 251), tip])
    elif kind == "spindle":
        profile = [(96, 48), (146, 48), (179, 104), (221, 104), (259, 65),
                   (415, 65), (449, 103), (515, 103), (541, 84)]
        edge = [(x, 280-r) for x, r in profile] + [(x, 280+r) for x, r in profile[::-1]]
        stroke(edge+[edge[0]])
    elif kind == "plate":
        draw.rectangle((50, 170, 561, 360), outline=ink, width=4)
        draw.ellipse((80, 187, 130, 338), outline=ink, width=4)
    elif kind == "taper":
        stroke([(60, 225), (531, 128), (531, 432), (60, 335), (60, 225)])
    elif kind == "ellipse":
        draw.ellipse((50, 190, 561, 346), outline=ink, width=5)
    else:
        raise AssertionError(kind)

    if angle:
        image = image.rotate(angle, expand=True, fillcolor="#fdfcf9", resample=Image.Resampling.BILINEAR)
    if low:
        image.thumbnail((175, 175))
    path = tmp_path/(kind+".jpg")
    image.save(path)
    return path


@pytest.mark.parametrize("kind", ["cylinder", "frustum", "waist", "transparent", "spindle"])
@pytest.mark.parametrize("angle,low", [(0, False), (24, False), (167, True)])
def test_cap_and_silhouette_drive_station_radii(tmp_path, kind, angle, low):
    spec = infer_universal_sketch(sketch(tmp_path, kind, angle=angle, low=low))
    part, = spec["parts"]
    assert part["operation"] == "revolve"
    profile = part["parameters"]["profile"][1:-1]
    assert profile[-1][1] > 90
    radii = [p[0] for p in profile]
    if kind in ("cylinder", "transparent"):
        assert max(radii) == pytest.approx(35, abs=2)
        assert max(radii)-min(radii) < 2
    if kind == "frustum":
        assert radii[-1]/radii[0] == pytest.approx(1.47, abs=.1)
    if kind in ("waist", "spindle"):
        assert min(radii[1:-1]) < .70*max(radii)


@pytest.mark.parametrize("kind", ["hexagon", "plate", "ellipse", "taper"])
def test_no_implicit_depth_for_planar_or_conflicting_marks(tmp_path, kind):
    path = sketch(tmp_path, kind)
    out = tmp_path/"out"
    assert try_universal_sketch(path, out, volume_only=True) is None
    assert not out.exists()
    part, = infer_universal_sketch(path)["parts"]
    assert part["operation"] == "profile_extrude"
    if kind == "plate":
        assert len(part["parameters"]["holes"]) == 1


@pytest.mark.parametrize("kind,mode", [("block", "cuboid"), ("waist", "revolved")])
def test_lifted_step_and_selective_drawing(tmp_path, kind, mode):
    import cadquery as cq
    import ezdxf
    from make3d.engineering_drawing import drawing

    path = sketch(tmp_path, kind, angle=24, low=True)
    out = tmp_path/"out"
    result = try_universal_sketch(path, out, volume_only=True)
    assert result["metrics"]["recovery"]["volume_mode"] == mode
    assert result["concept_only"]
    assert result == json.loads(Path(result["receipt"]).read_bytes())
    assert not list(tmp_path.rglob("*.dxf"))
    solid, = cq.importers.importStep(result["files"]["step"]).solids().vals()
    assert solid.isValid() and solid.Volume() > 100_000
    bounds = solid.BoundingBox()
    assert min(bounds.xlen, bounds.ylen, bounds.zlen) > 45
    part, = result["spec"]["parts"]
    _, target = drawing(result, out, node=part["name"])
    assert not ezdxf.readfile(target/"sheet.dxf").audit().has_errors
