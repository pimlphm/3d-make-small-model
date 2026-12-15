"""Inspection overlays in A3 paper coordinates, shared between SVG and model-space DXF."""
import math
from pathlib import Path
from xml.etree import ElementTree as ET

import ezdxf
from ezdxf.enums import TextEntityAlignment
from PIL import Image, ImageDraw

from .drawing_sheet import _width, num

_RADIUS = 3.65
_COLORS = {"待检": "#1759ac", "待核定": "#9b5c08", "待复核": "#7943b2",
           "合格": "#007948", "不合格": "#c62532"}


def _obstacles(source):
    """Rasterize only linework and text bounds at 0.5 mm for fast placement."""
    mask = Image.new("L", (840, 594))
    pen = ImageDraw.Draw(mask)
    labels = []
    for node in ET.parse(Path(source) / "sheet.svg").iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "polyline":
            pen.line([float(v)*2 for v in node.get("points").replace(",", " ").split()], 1)
        elif tag == "circle":
            x, y, r = (2*float(node.get(k)) for k in ("cx", "cy", "r"))
            pen.ellipse((x-r, y-r, x+r, y+r), outline=1)
        elif tag == "text":
            x, y, height = (2*float(node.get(k)) for k in ("x", "y", "font-size"))
            w = height*_width(node.text or "")
            if node.get("transform"):
                w, height = height, w
            if node.get("text-anchor") != "middle":
                x += w/2
            labels.append((x-w/2-1, y-height/2-1, x+w/2+1, y+height/2+1))
    for rect in labels:
        pen.rectangle(rect, 4)
    return mask


def _dimension_axes(sheet):
    return {(a["x"], a["y"]): a for a in sheet.get("anchors", ())}


def _leader(item, axes):
    x, y, ax, ay = (item[k] for k in ("x", "y", "ax", "ay"))
    distance = math.hypot(x-ax, y-ay)
    u, v = (x-ax)/distance, (y-ay)/distance
    gap = .6
    if item["kind"] == "dimension":
        anchor = axes.get((ax, ay), {})
        value = num(item["nominal"]) if item.get("nominal") is not None else item.get("label", "")
        text = ("Ø" if anchor.get("diameter") else "") + value
        # Parameter table values use 3.6 mm type, projected dimensions 2.95 mm.
        height = min(3.6, item["spacing"]*.57) if item.get("table") else 2.95
        w, h = height*.5*_width(text)+.7, height*.5+.775
        if anchor.get("vertical"):
            w, h = h, w
        gap = min(w/max(abs(u), 1e-8), h/max(abs(v), 1e-8))
    gap = min(gap, distance-_RADIUS-.5)
    return (ax+u*gap, ay+v*gap), (x-u*_RADIUS, y-v*_RADIUS)


def _reserve(pen, item, axes):
    x, y = 2*item["x"], 2*item["y"]
    r = 2*_RADIUS
    pen.line([(2*a, 2*b) for a, b in _leader(item, axes)], 3, width=2)
    pen.ellipse((x-r, y-r, x+r, y+r), fill=10)


def _candidates(item, axes, note_column):
    ax, ay = item["ax"], item["ay"]
    if item.get("table"):
        yield ax + 15.5, ay
        yield ax - 15.5, ay
    if item["kind"] == "note":
        # The four notes have separate 9.8 mm rows to the left of the title block.
        yield note_column, ay
        yield min(240, ax+10), ay
    vertical = axes.get((ax, ay), {}).get("vertical")
    for distance in (11, 16, 23, 32, 45, 64, 90, 128):
        for degrees in (0, 45, -45, 90, -90, 135, -135, 180, 22.5, -22.5, 67.5, -67.5, 112.5, -112.5, 157.5, -157.5):
            angle = math.radians(degrees - (180 if vertical else 90))
            yield ax+distance*math.cos(angle), ay+distance*math.sin(angle)


def _locate(item, axes, mask, note_column):
    if item["kind"] == "note" and note_column > 240:
        # The sheet fits even the longest notes to x <= 237. Use the narrow
        # gutter before the title block at 245 and leave room for a short leader.
        x, y = 240.8, item["ay"]-3.8
        if 240 <= y <= 283.5 and mask.crop((2*x-9, 2*y-9, 2*x+9, 2*y+9)).getextrema()[1] < 10:
            return x, round(y, 4)
    if item.get("table") and item["spacing"] >= 9:
        # The numeric value is centered in a 42 or 44 mm wide cell. Retain
        # the bubble in the cell gutter even when close to the grid line.
        for dx in (15.5, -15.5):
            x, y = item["ax"]+dx, item["ay"]
            if mask.crop((2*x-8, 2*y-8, 2*x+8, 2*y+8)).getextrema()[1] < 3:
                return x, round(y, 4)
    best = math.inf
    point = None
    px = mask.load()
    for x, y in _candidates(item, axes, note_column):
        if not 13.5 <= x <= 406.5:
            continue
        if item.get("table"):
            if not 132 <= y <= 230.5:
                continue
        elif item["kind"] == "dimension":
            if not 30.5 <= y <= 230.5 or (x > 254 and y > 132):
                continue
        elif not 13.5 <= y <= 283.5 or (item["kind"] == "note" and x > 240.5):
            continue
        if math.hypot(x-item["ax"], y-item["ay"]) <= _RADIUS+1.2:
            continue
        # A free circle takes priority over crossing one thin witness line.
        score = mask.crop((2*x-9, 2*y-9, 2*x+9, 2*y+9)).getextrema()[1]*100
        if score >= best:
            continue
        (a, b), (c, d) = _leader(dict(item, x=x, y=y), axes)
        steps = max(1, math.ceil(2*math.hypot(c-a, d-b)))
        for i in range(1, steps):
            u = round(2*(a+(c-a)*i/steps))
            v = round(2*(b+(d-b)*i/steps))
            if 0 <= u < 840 and 0 <= v < 594:
                score += px[u, v]**2
        if score < best:
            best, point = score, (round(x, 4), round(y, 4))
            if not best:
                break
    if point is None:
        raise ValueError("检验气泡的锚点超出图框")
    return point


def place_balloons(sheet, features, source):
    """Respect pinned centres before laying out the remainder. Inputs stay untouched."""
    items = [dict(f) for f in features]
    pinned, auto = [], []
    for item in items:
        x, y = item.get("x"), item.get("y")
        if x is not None and y is not None and math.isfinite(x) and math.isfinite(y):
            x = max(4.25, min(415.75, x))
            y = max(4.25, min(292.75, y))
            if math.hypot(x-item["ax"], y-item["ay"]) > _RADIUS+1.2:
                item.update(x=x, y=y)
                pinned.append(item)
                continue
        auto.append(item)
    if auto:
        axes = _dimension_axes(sheet)
        mask = _obstacles(source)
        pen = ImageDraw.Draw(mask)
        note_column = max((f["ax"] for f in auto if f["kind"] == "note"), default=0) + 10
        for item in pinned:
            _reserve(pen, item, axes)
        for item in auto:
            item["x"], item["y"] = _locate(item, axes, mask, note_column)
            _reserve(pen, item, axes)
    return items


def render_balloons(sheet, features, source, output) -> None:
    """Keep the native drawing and all dimension objects, adding three editable layers."""
    source, output = Path(source), Path(output)
    items = place_balloons(sheet, features, source)
    axes = _dimension_axes(sheet)
    factor = sheet["paper_to_model"]
    doc = ezdxf.readfile(source/"sheet.dxf")
    model = doc.modelspace()
    for layer, weight in (("BALLOON", 35), ("BALLOON_LEADER", 20), ("BALLOON_ID", 25)):
        doc.layers.add(layer, color=5, lineweight=weight)

    def xy(a, b):
        return factor*a, factor*(297-b)

    svg = (source/"sheet.svg").read_text(encoding="utf8")
    body, end, tail = svg.rpartition("</svg>")
    if not end:
        raise ValueError("无效的工程图 SVG")
    overlay = [body]
    for item in items:
        number = str(int(item["id"]))
        x, y = item["x"], item["y"]
        (a, b), (c, d) = _leader(item, axes)
        color = _COLORS.get(item["status"], _COLORS["待检"])
        rgb = int(color[1:], 16)
        h = min(3.85, 8.4/len(number))
        model.add_line(xy(a,b), xy(c,d), dxfattribs={"layer":"BALLOON_LEADER", "true_color":rgb})
        model.add_circle(xy(x,y), _RADIUS*factor, dxfattribs={"layer":"BALLOON", "true_color":rgb})
        text = model.add_text(number, dxfattribs={"layer":"BALLOON_ID", "true_color":rgb,
                                                  "height":h*.78*factor})
        text.set_placement(xy(x,y), align=TextEntityAlignment.MIDDLE_CENTER)
        overlay.append(
            f'<g class="balloon" data-balloon="{number}">'
            f'<line x1="{a}" y1="{b}" x2="{c}" y2="{d}" stroke="{color}" stroke-width=".2"/>'
            f'<circle cx="{x}" cy="{y}" r="{_RADIUS}" fill="white" stroke="{color}" stroke-width=".35"/>'
            f'<text x="{x}" y="{y}" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-size="{h}" font-weight="bold" fill="{color}">{number}</text></g>')
    output.mkdir(parents=True, exist_ok=True)
    doc.saveas(output/"balloon.dxf")
    (output/"balloon.svg").write_text("".join(overlay)+end+tail, encoding="utf8")
