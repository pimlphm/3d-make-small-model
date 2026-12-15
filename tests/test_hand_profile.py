import math

import pytest
from PIL import Image, ImageDraw

from make3d.hand_profile import trace_hand_profile


def _sketch(tmp_path, draw):
    path = tmp_path / "drawing.png"
    image = Image.new("RGB", (640, 460), "white")
    draw(ImageDraw.Draw(image))
    image.save(path)
    return path


def _assert_continuous(loop):
    for before, after in zip(loop, loop[1:] + loop[:1], strict=True):
        assert before["end"] == after["start"]


def test_notched_profile_and_editable_round_holes(tmp_path):
    def draw(pen):
        outline = [(75, 67), (521, 76), (515, 207), (384, 204), (380, 366), (74, 373)]
        pen.line(outline + [outline[0]], fill="black", width=6, joint="curve")
        pen.ellipse((121, 114, 197, 190), outline="black", width=5)
        pen.ellipse((258, 248, 315, 305), outline="black", width=4)
        pen.text((539, 386), "A", fill="black")

    result = trace_hand_profile(_sketch(tmp_path, draw))
    assert result is not None
    assert (result["width_px"], result["height_px"]) == (640, 460)
    assert len(result["outer"]) == 6
    assert all(piece["kind"] == "line" for piece in result["outer"])
    _assert_continuous(result["outer"])
    holes = result["holes"]
    assert len(holes) == 2 and all(len(hole) == 1 and hole[0]["kind"] == "circle" for hole in holes)
    assert holes[0][0]["center"] == pytest.approx([159, 152], abs=1)
    assert holes[0][0]["radius"] == pytest.approx(36, abs=1.2)
    assert result["fit"]["contour_ink_fraction"] > .97
    assert result["fit"]["max_error_px"] < 4.5


def test_mildly_uneven_arc_on_orthographic_part(tmp_path):
    def draw(pen):
        curve = []
        for i in range(121):
            angle = -math.pi/2 + math.pi*i/120
            radius = 94 + .65*math.sin(19*angle)
            curve.append((390 + radius*math.cos(angle), 226 + radius*math.sin(angle)))
        points = [(114, 132), *curve, (114, 320)]
        pen.line(points + [points[0]], fill="black", width=5, joint="curve")
        pen.ellipse((186, 205, 228, 247), outline="black", width=4)

    result = trace_hand_profile(_sketch(tmp_path, draw))
    assert result is not None
    outline = result["outer"]
    assert any(piece["kind"] == "arc" for piece in outline)
    assert len(outline) <= 8
    _assert_continuous(outline)
    assert len(result["holes"]) == 1


def test_rejects_multiple_independent_closed_views(tmp_path):
    def draw(pen):
        pen.rectangle((62, 80, 273, 320), outline="black", width=6)
        pen.rectangle((338, 117, 598, 286), outline="black", width=6)
        pen.ellipse((126, 157, 208, 239), outline="black", width=5)

    assert trace_hand_profile(_sketch(tmp_path, draw)) is None


def test_rejects_crossed_regions_and_open_perimeter(tmp_path):
    def draw_cross(pen):
        pen.rectangle((62, 80, 555, 343), outline="black", width=5)
        pen.line((168, 80, 485, 343), fill="black", width=5)

    def draw_gap(pen):
        pen.line([(76, 137), (76, 79), (560, 79), (560, 340), (76, 340), (76, 192)], fill="black", width=6)

    assert trace_hand_profile(_sketch(tmp_path, draw_cross)) is None
    assert trace_hand_profile(_sketch(tmp_path, draw_gap)) is None
