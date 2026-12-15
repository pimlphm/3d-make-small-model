"""Native line, arc and circle geometry for edited sketches and CAD export."""

import math


MAX_LOOPS = 17
MAX_CURVES = 96
PROFILE_COORD_LIMIT = 20_000
_POINT_SCHEMA = {"type": "array", "minItems": 2, "maxItems": 2,
                 "items": {"type": "number", "minimum": -PROFILE_COORD_LIMIT, "maximum": PROFILE_COORD_LIMIT}}
_CURVE_FIELDS = {"line": ("start", "end"), "arc": ("start", "mid", "end"), "circle": ("center", "radius")}


def _curve_schema(kind, fields):
    return {"type": "object", "additionalProperties": False, "required": ["kind", *fields],
            "properties": {"kind": {"type": "string", "enum": [kind]},
                           **{name: ({"type": "number", "minimum": .01, "maximum": PROFILE_COORD_LIMIT}
                                     if name == "radius" else _POINT_SCHEMA) for name in fields}}}


LOOP_SCHEMA = {"type": "array", "minItems": 1, "maxItems": MAX_CURVES,
               "items": {"anyOf": [_curve_schema(kind, fields) for kind, fields in _CURVE_FIELDS.items()]}}
HOLES_SCHEMA = {"type": "array", "maxItems": MAX_LOOPS - 1, "items": LOOP_SCHEMA}


def arc_parameters(curve):
    """Center, radius and DXF counterclockwise angles for the arc through mid."""
    ax, ay = curve["start"]
    mx, my = curve["mid"]
    bx, by = curve["end"]
    ux, uy, vx, vy = mx - ax, my - ay, bx - ax, by - ay
    determinant = 2 * (ux * vy - uy * vx)
    if abs(determinant) <= 1e-10 * max(1, ux * ux + uy * uy, vx * vx + vy * vy):
        raise ValueError("圆弧的三个点不能共线。")
    u2, v2 = ux * ux + uy * uy, vx * vx + vy * vy
    cx = ax + (u2 * vy - v2 * uy) / determinant
    cy = ay + (ux * v2 - vx * u2) / determinant
    angles = [math.degrees(math.atan2(y - cy, x - cx)) % 360 for x, y in ((ax, ay), (mx, my), (bx, by))]
    start, mid, end = angles
    if (mid - start) % 360 > (end - start) % 360:
        start, end = end, start
    return [cx, cy], math.hypot(ax - cx, ay - cy), start, end


def _number(item, low, high):
    if type(item) not in (int, float) or not low <= item <= high:
        raise ValueError("轮廓坐标或半径超出允许范围。")
    return float(item)


def validate_loop(loop):
    if not isinstance(loop, list) or not 1 <= len(loop) <= MAX_CURVES:
        raise ValueError("轮廓需要一个圆或一组首尾相接的线段和圆弧。")
    result = []
    for curve in loop:
        kind = curve.get("kind") if isinstance(curve, dict) else None
        if not isinstance(kind, str) or kind not in _CURVE_FIELDS or set(curve) != {"kind", *_CURVE_FIELDS[kind]}:
            raise ValueError("轮廓图元的类型或坐标字段无效。")
        value = {"kind": kind}
        for key in _CURVE_FIELDS[kind]:
            if key == "radius":
                value[key] = _number(curve[key], .01, PROFILE_COORD_LIMIT)
            else:
                point = curve[key]
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError("轮廓节点必须有两个坐标。")
                value[key] = [_number(v, -PROFILE_COORD_LIMIT, PROFILE_COORD_LIMIT) for v in point]
        if kind == "circle" and len(loop) != 1:
            raise ValueError("完整圆应单独形成一条闭环。")
        if kind != "circle" and math.dist(value["start"], value["end"]) < .01:
            raise ValueError("轮廓包含过短的线段或圆弧。")
        if kind == "arc":
            arc_parameters(value)
        result.append(value)
    if result[0]["kind"] != "circle":
        if any(a["end"] != b["start"] for a, b in zip(result, result[1:] + result[:1])):
            raise ValueError("轮廓图元的端点未闭合。")
    return result


def validate_profile(outer, holes):
    if not isinstance(holes, list) or len(holes) >= MAX_LOOPS:
        raise ValueError("轮廓内孔数量超出支持范围。")
    outer, holes = validate_loop(outer), [validate_loop(loop) for loop in holes]
    if len(outer) + sum(map(len, holes)) > 256:
        raise ValueError("轮廓图元数量超出支持范围。")
    return outer, holes


def loop_bounds(loop):
    points = []
    for curve in loop:
        kind = curve["kind"]
        if kind == "line":
            points.extend((curve["start"], curve["end"]))
        elif kind == "circle":
            x, y = curve["center"]
            r = curve["radius"]
            points.extend(((x - r, y - r), (x + r, y + r)))
        else:
            (x, y), r, start, end = arc_parameters(curve)
            points.extend((curve["start"], curve["end"]))
            for angle, point in [(0, (x + r, y)), (90, (x, y + r)), (180, (x - r, y)), (270, (x, y - r))]:
                if (angle - start) % 360 <= (end - start) % 360:
                    points.append(point)
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def extrude_profile(outer, holes, height):
    import cadquery as cq

    def vector(point):
        return cq.Vector(*point, 0)

    def face(loop):
        edges = []
        for curve in loop:
            if curve["kind"] == "circle":
                edge = cq.Edge.makeCircle(curve["radius"], vector(curve["center"]))
            elif curve["kind"] == "arc":
                edge = cq.Edge.makeThreePointArc(vector(curve["start"]), vector(curve["mid"]), vector(curve["end"]))
            else:
                edge = cq.Edge.makeLine(vector(curve["start"]), vector(curve["end"]))
            edges.append(edge)
        wire = cq.Wire.assembleEdges(edges)
        result = cq.Face.makeFromWires(wire)
        if not result.isValid() or result.Area() <= 1e-7:
            raise ValueError("轮廓闭环有自交或无法生成平面。")
        return wire, result

    profile, outer_face = face(outer)
    interiors = [face(loop) for loop in holes]
    for i, (wire, hole) in enumerate(interiors):
        if profile.distance(wire) <= 1e-6 or not math.isclose(outer_face.intersect(hole).Area(), hole.Area(), rel_tol=1e-7):
            raise ValueError("内孔必须完全位于外轮廓中，且不能接触边缘。")
        if any(wire.distance(other) <= 1e-6 or hole.intersect(other_face).Area() > 1e-7
               for other, other_face in interiors[:i]):
            raise ValueError("内孔不能相交、相切或相互包含。")
    volume = (outer_face.Area() - sum(hole.Area() for _, hole in interiors)) * height
    solid = cq.Solid.extrudeLinear(profile, [wire for wire, _ in interiors], cq.Vector(0, 0, height))
    if volume <= 0 or not solid.isValid() or not math.isclose(solid.Volume(), volume, rel_tol=1e-7, abs_tol=1e-7):
        raise ValueError("拉伸实体与已验证的轮廓和孔面积不一致。")
    return solid
