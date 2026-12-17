"""Read a single orthogonal stepped shaft directly from a unit-tagged text DXF."""
import hashlib
import io
import math
from pathlib import Path

from PIL import Image, ImageDraw

from .shaft_profile import _export_shaft, _MAX_SECTIONS


_UNITS = {1: ("in", 25.4), 2: ("ft", 304.8), 4: ("mm", 1.), 5: ("cm", 10.), 6: ("m", 1000.)}
_BAD = "请提供单一闭合、共轴的水平或竖直阶梯轴外轮廓，移除标注、中心线及其他视图。"


def _segments(entity):
    kind = entity.dxftype()
    if kind not in {"LINE", "LWPOLYLINE", "POLYLINE"}:
        raise ValueError(_BAD)
    if (tuple(entity.dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1)
            or entity.dxf.get("thickness", 0) or entity.dxf.get("invisible", 0)):
        raise ValueError(_BAD)
    if kind == "LINE":
        return [(entity.dxf.start, entity.dxf.end)]
    if kind == "LWPOLYLINE" or (kind == "POLYLINE" and entity.is_2d_polyline):
        if entity.has_arc or entity.has_width or len(entity) > 513:
            raise ValueError("DXF 轮廓仅支持无弧段、无宽度的直线多段线。")
        vertices = list(entity.vertices_in_wcs() if kind == "LWPOLYLINE" else entity.points_in_wcs())
        if len(vertices) < 2:
            raise ValueError(_BAD)
        if entity.is_closed and vertices[0] != vertices[-1]:
            vertices.append(vertices[0])
        return list(zip(vertices, vertices[1:]))
    raise ValueError("DXF 仅支持由 LINE、LWPOLYLINE 或二维 POLYLINE 构成的单个阶梯轴外轮廓。")


def _outline(raw):
    import ezdxf

    if not 0 < len(raw) <= 10*1024**2 or b"\x00" in raw:
        raise ValueError("请选择 10 MB 以内的文本 DXF。")
    try:
        doc = ezdxf.read(io.StringIO(raw.decode("utf-8-sig", errors="replace"), newline=None))
    except Exception as exc:
        raise ValueError("无法读取文本 DXF 图纸。") from exc
    unit_id = doc.header.get("$INSUNITS", 0)
    if unit_id not in _UNITS:
        raise ValueError("DXF 须声明图纸单位，支持毫米、厘米、米、英寸或英尺。")
    unit, factor = _UNITS[unit_id]
    edges = []
    for entity in doc.modelspace():
        for a, b in _segments(entity):
            if len(edges) >= 512 or any(not math.isfinite(c) or abs(c*factor) > 1.e9 for c in (*a, *b)):
                raise ValueError("DXF 轮廓超出坐标或线段数量限制。")
            if a.z or b.z:
                raise ValueError("请提供 XY 平面上的二维外轮廓。")
            # Snap the last decimal places of coincident DXF endpoints only.
            p, q = [tuple(round(c*factor, 8) for c in (pt.x, pt.y)) for pt in (a, b)]
            if (p[0] == q[0]) == (p[1] == q[1]):
                raise ValueError(_BAD)
            edges.append((p, q))
    if not edges:
        raise ValueError(_BAD)
    return unit, factor, edges


def _merged(spans):
    """Unite adjacent line fragments; reject duplicates and any overlap."""
    merged = []
    for lo, hi in sorted(spans):
        if merged and lo < merged[-1][1]:
            raise ValueError(_BAD)
        if merged and lo == merged[-1][1]:
            merged[-1] = (merged[-1][0], hi)
        else:
            merged.append((lo, hi))
    return merged


def _sections(edges):
    # Choose +X for horizontal drawings and -Y for vertical ones so that the
    # tabulated stations follow the same order as an upright paper view.
    xx, yy = zip(*(p for edge in edges for p in edge))
    width, height = max(xx)-min(xx), max(yy)-min(yy)
    if min(width, height) < .1 or max(width, height) < 1.15*min(width, height):
        raise ValueError(_BAD)
    vertical = height > width
    axial, faces = [], {}
    for p, q in edges:
        (a, r), (b, s) = [(-y, x) if vertical else (x, y) for x, y in (p, q)]
        if a == b:
            faces.setdefault(a, []).append((min(r, s), max(r, s)))
        else:
            axial.append((min(a, b), max(a, b), r))
    z = sorted(set(faces) | {c for a, b, _ in axial for c in (a, b)})
    length = round(z[-1] - z[0], 8)
    if not 1 <= length <= 20000:
        raise ValueError("DXF 轴长须在 1 至 20000 mm 范围内。")
    center, previous, rows = None, None, []
    for i, station in enumerate(z):
        # Between successive axial endpoints there must be exactly two
        # opposed parallel boundaries. Validate every transverse face as well,
        # including the two end caps and both halves of each shoulder.
        current = None
        if i + 1 < len(z):
            sides = sorted(r for a, b, r in axial if a <= station < b)
            if len(sides) != 2 or sides[0] == sides[1]:
                raise ValueError(_BAD)
            current = tuple(sides)
            midpoint = sum(sides)/2
            if center is None:
                center = midpoint
            if abs(midpoint - center) > 1.e-7:
                raise ValueError(_BAD)
            end = round(z[i+1] - z[0], 8)
            if previous == current:
                rows[-1]["end_mm"] = end
            else:
                rows.append({"start_mm": round(station-z[0], 8), "end_mm": end,
                             "diameter_mm": round(sides[1]-sides[0], 8)})
        if current is None or previous is None:
            expected = [current or previous]
        else:
            expected = [(min(a, b), max(a, b)) for a, b in zip(previous, current) if a != b]
        if _merged(faces.get(station, [])) != expected:
            raise ValueError(_BAD)
        previous = current
    diam = [row["diameter_mm"] for row in rows]
    if (not 3 <= len(rows) <= _MAX_SECTIONS or max(diam[0], diam[-1]) >= max(diam)
            or min(diam) < .1 or min(row["end_mm"]-row["start_mm"] for row in rows) < .01):
        raise ValueError(_BAD)
    for i, row in enumerate(rows):
        w = row["end_mm"] - row["start_mm"]
        disk = (0 < i < len(rows)-1 and diam[i] >= 1.75*max(diam[i-1], diam[i+1])
                and w <= min(.72*diam[i], .3*length))
        row["role"] = "journal" if diam[i] == min(diam) else "disk" if disk else "step"
    return {"orientation": "vertical" if vertical else "horizontal", "sections": rows,
            "length_mm": length, "axis_coordinate_mm": center}


def _preview(edges, profile, path):
    # Rasterisation is for the comparison view only. CAD always uses the
    # section coordinates above, never a measurement of this PNG.
    xx, yy = zip(*(p for edge in edges for p in edge))
    scale = profile["length_mm"] / 1280
    size = (round((max(xx)-min(xx))/scale)+81, round((max(yy)-min(yy))/scale)+81)
    page = Image.new("RGB", size, "white")
    pen = ImageDraw.Draw(page)
    for edge in edges:
        pts = [(40+round((x-min(xx))/scale), 40+round((max(yy)-y)/scale)) for x, y in edge]
        pen.line(pts, fill="#273a4b", width=3)
    vertical = profile["orientation"] == "vertical"
    profile.update(axis_start_xy_px=[(size[0]-1)/2, 40] if vertical else [40, (size[1]-1)/2],
                   axis_direction_xy=[0, 1] if vertical else [1, 0], preview_mm_per_px=scale)
    page.save(path)
    return list(size)


def build_shaft_dxf(path, out, *, progress=None, bare_shaft=False):
    """Build exact metric stations, annotated preview and the normal rotating-machine receipt."""
    if progress:
        progress("正在读取 DXF 单位、轴径及台阶位置")
    with Path(path).open("rb") as stream:
        raw = stream.read(10*1024**2 + 1)
    unit, factor, edges = _outline(raw)
    profile = _sections(edges)
    digest = hashlib.sha256(raw).hexdigest()
    profile.update(source_format="DXF", drawing_unit=unit, mm_per_drawing_unit=factor, source_dxf_sha256=digest)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    schematic = out / "machine-input.png"
    size = _preview(edges, profile, schematic)
    metadata = {"original_sha256": digest, "original_bytes": len(raw), "original_format": "DXF",
                "model_dimensions": size, "model_image_format": "PNG",
                "model_image_sha256": hashlib.sha256(schematic.read_bytes()).hexdigest()}
    return _export_shaft(schematic, metadata, out, profile, progress, profile["length_mm"],
                         bare_shaft=bare_shaft)
