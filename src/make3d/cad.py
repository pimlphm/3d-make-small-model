"""Bounded parametric solid modelling with a real OpenCascade STEP export.

This module interprets data, never model-generated Python. Lengths are millimetres
and the default rotation axis of cylinders, profiles and blade rows is Z. Blade
sections are illustrative polygons or cambered lofts, not an aerodynamic design
standard.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"
MAX_PARTS = 128
MAX_SOLIDS = 1200
MAX_DIMENSION = 20000.0
ARRAY_OPERATIONS = ("bolt_row", "nut_row", "blade_row", "airfoil_blade_row", "cylinder_row", "profiled_blade_row", "radial_blade_row")
AERO_OPERATIONS = {"profiled_blade", "profiled_blade_row", "aero_blisk", "aero_disk", "radial_blade_row"}


def _number_schema(low: float, high: float) -> dict:
    return {"type": "number", "minimum": low, "maximum": high}


def _vector_schema(size: int, low: float, high: float) -> dict:
    return {"type": "array", "minItems": size, "maxItems": size,
            "items": _number_schema(low, high)}


def _params(fields: dict) -> dict:
    return {"type": "object", "additionalProperties": False,
            "required": list(fields), "properties": fields}


_POSITIVE = _number_schema(0.01, MAX_DIMENSION)
_PROFILE = {"type": "array", "minItems": 3, "maxItems": 128,
            "items": _vector_schema(2, -MAX_DIMENSION, MAX_DIMENSION)}
PARAMETER_SCHEMAS = {
    "pipe": _params({"path": {"type": "array", "minItems": 2, "maxItems": 24,
                               "items": _vector_schema(3, -MAX_DIMENSION, MAX_DIMENSION)},
                     "radius": _POSITIVE}),
    "box": _params({"size": _vector_schema(3, 0.01, MAX_DIMENSION)}),
    "cylinder": _params({"radius": _POSITIVE, "height": _POSITIVE}),
    "cylinder_row": _params({"radius": _POSITIVE, "height": _POSITIVE,
                             "orbit_radius": _POSITIVE,
                             "count": {"type": "integer", "minimum": 2, "maximum": 120}}),
    "bolt_row": _params({"radius": _POSITIVE, "grip": _POSITIVE, "orbit_radius": _POSITIVE,
                          "count": {"type": "integer", "minimum": 2, "maximum": 48}}),
    "nut_row": _params({"radius": _POSITIVE, "orbit_radius": _POSITIVE,
                         "count": {"type": "integer", "minimum": 2, "maximum": 48}}),
    "cone": _params({"radius_bottom": _number_schema(0, MAX_DIMENSION),
                     "radius_top": _number_schema(0, MAX_DIMENSION), "height": _POSITIVE}),
    "tube": _params({"outer_radius": _POSITIVE, "inner_radius": _POSITIVE,
                     "height": _POSITIVE}),
    "revolve": _params({"profile": _PROFILE, "angle": _number_schema(1, 360)}),
    "extrude": _params({"polygon": _PROFILE, "height": _POSITIVE}),
    "airfoil_blade_row": _params({"root_radius": _POSITIVE, "tip_radius": _POSITIVE,
                          "root_chord": _POSITIVE, "tip_chord": _POSITIVE,
                          "thickness_ratio": _number_schema(.025, .3),
                          "camber_ratio": _number_schema(-.15, .15),
                          "stagger_root_deg": _number_schema(-75, 75),
                          "stagger_tip_deg": _number_schema(-75, 75),
                          "sweep": _number_schema(-MAX_DIMENSION, MAX_DIMENSION),
                          "lean": _number_schema(-MAX_DIMENSION, MAX_DIMENSION),
                          "count": {"type": "integer", "minimum": 2, "maximum": 120}}),
    "blade_row": _params({"root_radius": _POSITIVE, "tip_radius": _POSITIVE,
                          "chord": _POSITIVE, "thickness": _POSITIVE,
                          "twist_deg": _number_schema(-75, 75),
                          "sweep": _number_schema(-MAX_DIMENSION, MAX_DIMENSION),
                          "count": {"type": "integer", "minimum": 2, "maximum": 120}}),
}

# New smooth constructions are explicit operations: historical airfoil recipes
# retain their original numerical convention and geometry.
from .blade_geometry import BLADE_FIELDS, BLISK_FIELDS
from .profile_geometry import HOLES_SCHEMA, LOOP_SCHEMA, validate_profile
PARAMETER_SCHEMAS.update({
    "profiled_blade": _params(BLADE_FIELDS),
    "profiled_blade_row": _params({**BLADE_FIELDS, "count": {"type": "integer", "minimum": 2, "maximum": 64}}),
    "radial_blade_row": _params({"count": {"type": "integer", "minimum": 3, "maximum": 32},
                                 "root_radius": _POSITIVE, "tip_radius": _POSITIVE,
                                 "centerline_deg": _vector_schema(7, -180, 180),
                                 "sector_width_deg": _vector_schema(7, .01, 120)}),
    "aero_blisk": _params(BLISK_FIELDS),
    "aero_disk": _params(BLISK_FIELDS),
    "profile_extrude": _params({"outer": LOOP_SCHEMA, "holes": HOLES_SCHEMA, "height": _POSITIVE}),
})

CUTTER_KINDS = ("box", "cylinder", "cone", "tube", "revolve", "cylinder_row")
CUTTER_SCHEMA = {"anyOf": [
    {"type": "object", "additionalProperties": False,
     "required": ["operation", "parameters", "position", "rotation"],
     "properties": {"operation": {"type": "string", "enum": [operation]},
                    "parameters": PARAMETER_SCHEMAS[operation],
                    "position": _vector_schema(3, -MAX_DIMENSION, MAX_DIMENSION),
                    "rotation": _vector_schema(3, -360, 360)}}
    for operation in CUTTER_KINDS
]}

CAD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "units", "assumptions", "parts"],
    "properties": {
        "name": {"type": "string", "pattern": NAME_PATTERN},
        "units": {"type": "string", "enum": ["mm"]},
        "assumptions": {"type": "array", "maxItems": 32,
                        "items": {"type": "string", "minLength": 1, "maxLength": 500}},
        "parts": {"type": "array", "minItems": 1, "maxItems": MAX_PARTS,
                  "items": {"anyOf": [
                      {"type": "object", "additionalProperties": False,
                       "required": ["name", "operation", "parameters", "position", "rotation", "color"],
                       "properties": {
                           "name": {"type": "string", "pattern": NAME_PATTERN},
                           "operation": {"type": "string", "enum": [operation]},
                           "parameters": parameters,
                           "position": _vector_schema(3, -MAX_DIMENSION, MAX_DIMENSION),
                           "rotation": _vector_schema(3, -360, 360),
                           "color": _vector_schema(4, 0, 1),
                           "cuts": {"type": "array", "maxItems": 16, "items": CUTTER_SCHEMA},
                       }} for operation, parameters in PARAMETER_SCHEMAS.items()
                  ]}},
    },
}


def _number(value: Any, low: float, high: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a real JSON number")
    if not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"{label} must be finite and in [{low}, {high}]")
    return float(value)


def _vector(value: Any, length: int, low: float, high: float, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"{label} must contain {length} numbers")
    return [_number(item, low, high, label) for item in value]


def _polygon(value: Any, label: str, radial: bool = False) -> list[list[float]]:
    if not isinstance(value, list) or not 3 <= len(value) <= 128:
        raise ValueError(f"{label} must contain 3..128 two-dimensional vertices")
    points = [_vector(point, 2, -MAX_DIMENSION, MAX_DIMENSION, label) for point in value]
    if points[0] == points[-1]:
        points.pop()
    if len(points) < 3 or len(set(map(tuple, points))) != len(points):
        raise ValueError(f"{label} must contain distinct vertices")
    if radial and any(point[0] < 0 for point in points):
        raise ValueError(f"{label} radial coordinates must be non-negative")
    area = sum(a[0] * b[1] - a[1] * b[0]
               for a, b in zip(points, points[1:] + points[:1])) / 2
    if abs(area) < 1e-6:
        raise ValueError(f"{label} must enclose nonzero area")
    # Segment intersection also rejects bow-ties with a nonzero signed area.
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    def on_segment(a, b, c):
        return min(a[0], b[0]) - 1e-9 <= c[0] <= max(a[0], b[0]) + 1e-9 and \
            min(a[1], b[1]) - 1e-9 <= c[1] <= max(a[1], b[1]) + 1e-9
    for i, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
        for j, (c, d) in enumerate(zip(points, points[1:] + points[:1])):
            if j <= i + 1 or (i == 0 and j == len(points) - 1):
                continue
            p, q, r, s = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
            crossing = (p * q < 0 and r * s < 0)
            touching = any(abs(t) < 1e-9 and on_segment(x, y, z)
                           for t, x, y, z in [(p, a, b, c), (q, a, b, d),
                                              (r, c, d, a), (s, c, d, b)])
            if crossing or touching:
                raise ValueError(f"{label} must be a simple non-self-intersecting polygon")
    return points


def validate_cad(spec: Any) -> dict:
    """Check budgets and geometry semantics; return an independent normalized copy."""
    if not isinstance(spec, dict) or set(spec) != {"name", "units", "assumptions", "parts"}:
        raise ValueError("CAD specification requires exactly name, units, assumptions, parts")
    name = spec["name"]
    if not isinstance(name, str) or not re.fullmatch(NAME_PATTERN, name):
        raise ValueError("Invalid model name")
    if spec["units"] != "mm":
        raise ValueError("CAD units must be mm")
    assumptions = spec["assumptions"]
    if not isinstance(assumptions, list) or len(assumptions) > 32 or any(
        not isinstance(s, str) or not s.strip() or len(s) > 500 for s in assumptions
    ):
        raise ValueError("assumptions must contain at most 32 nonempty strings of at most 500 characters")
    if not isinstance(spec["parts"], list) or not 1 <= len(spec["parts"]) <= MAX_PARTS:
        raise ValueError(f"parts must contain 1..{MAX_PARTS} entries")
    names, expanded_names, parts, budget = set(), set(), [], 0
    for raw in spec["parts"]:
        expected = {"name", "operation", "parameters", "position", "rotation", "color"}
        if not isinstance(raw, dict) or not expected <= set(raw) or set(raw) - expected - {"cuts"}:
            raise ValueError(f"Each part requires exactly {sorted(expected)}")
        part_name = raw["name"]
        if not isinstance(part_name, str) or not re.fullmatch(NAME_PATTERN, part_name) or part_name in names:
            raise ValueError("Part names must be unique valid ASCII identifiers")
        names.add(part_name)
        operation = raw["operation"]
        if not isinstance(operation, str) or operation not in PARAMETER_SCHEMAS:
            raise ValueError(f"Unsupported operation {operation!r}")
        parameters = raw["parameters"]
        if not isinstance(parameters, dict) or set(parameters) != set(PARAMETER_SCHEMAS[operation]["required"]):
            raise ValueError(f"Incorrect parameters for {operation}")
        p = {}
        for key, value in parameters.items():
            if key in {"outer", "holes"}:
                continue
            if key == "path":
                if not isinstance(value, list) or not 2 <= len(value) <= 24:
                    raise ValueError("Pipe path must contain 2..24 three-dimensional points")
                p[key] = [_vector(v, 3, -MAX_DIMENSION, MAX_DIMENSION, "pipe path") for v in value]
                if any(math.dist(a, b) <= .01 for index, a in enumerate(p[key]) for b in p[key][index + 1:]):
                    raise ValueError("Pipe path must contain distinct stations separated by more than 0.01 mm")
            elif key == "size":
                p[key] = _vector(value, 3, 0.01, MAX_DIMENSION, key)
            elif key in {"centerline_deg", "sector_width_deg"}:
                field = PARAMETER_SCHEMAS[operation]["properties"][key]
                p[key] = _vector(value, field["minItems"], field["items"]["minimum"], field["items"]["maximum"], key)
            elif key in ("profile", "polygon"):
                p[key] = _polygon(value, key, radial=key == "profile")
            elif key == "count":
                bounds = PARAMETER_SCHEMAS[operation]["properties"][key]
                if isinstance(value, bool) or not isinstance(value, int) or not bounds["minimum"] <= value <= bounds["maximum"]:
                    raise ValueError("array count must be an integer within the operation's declared budget")
                p[key] = value
            else:
                field_schema = PARAMETER_SCHEMAS[operation]["properties"][key]
                if field_schema.get("type") == "string":
                    if not isinstance(value, str) or value not in field_schema["enum"]:
                        raise ValueError(f"Unsupported {key} in {operation}")
                    p[key] = value
                else:
                    p[key] = _number(value, field_schema["minimum"], field_schema["maximum"], key)
        if operation == "profile_extrude":
            p["outer"], p["holes"] = validate_profile(parameters["outer"], parameters["holes"])
        if operation == "radial_blade_row":
            if p["root_radius"] >= p["tip_radius"] or max(p["sector_width_deg"])*p["count"] >= 360:
                raise ValueError("Radial blades require a positive span and clearance between sectors.")
        if operation in {"profiled_blade", "profiled_blade_row", "aero_blisk", "aero_disk"}:
            from .blade_geometry import validate_geometry
            validate_geometry(p, blisk=operation in {"aero_blisk", "aero_disk"})
        if operation == "tube" and p["inner_radius"] >= p["outer_radius"]:
            raise ValueError("tube inner_radius must be smaller than outer_radius")
        if operation == "cone" and max(p["radius_bottom"], p["radius_top"]) <= 0:
            raise ValueError("A cone must have at least one positive radius")
        if operation == "pipe" and p["radius"] * 2 >= min(math.dist(a, b) for a, b in zip(p["path"], p["path"][1:])):
            raise ValueError("Pipe diameter must be smaller than every path segment")
        if operation in {"bolt_row", "nut_row"} and 2*p["radius"] >= p["orbit_radius"]*math.sin(math.pi/p["count"]):
            raise ValueError("Insufficient angular spacing for fastener heads")
        if operation == "cylinder_row" and p["orbit_radius"] <= p["radius"]:
            raise ValueError("Cylinder-row orbit_radius must exceed cylinder radius")
        if operation in ("blade_row", "airfoil_blade_row"):
            if p["root_radius"] >= p["tip_radius"]:
                raise ValueError("blade tip_radius must exceed root_radius")
            if operation == "blade_row" and p["thickness"] > p["chord"] * 0.5:
                raise ValueError("blade thickness must be no more than half its chord")
            if operation == "airfoil_blade_row" and max(p["root_chord"], p["tip_chord"]) > (p["tip_radius"] - p["root_radius"]) * 5:
                raise ValueError("airfoil chord exceeds five times the radial span")
        count = p["count"] if operation in ARRAY_OPERATIONS else 1
        budget += p["count"] + 1 if operation == "aero_blisk" else count
        if budget > MAX_SOLIDS:
            raise ValueError(f"Expanded solid budget exceeds {MAX_SOLIDS}")
        for index in range(count):
            expanded_name = f"{part_name}_{index:03d}" if operation in ARRAY_OPERATIONS else part_name
            if expanded_name in expanded_names:
                raise ValueError("Expanded array names collide with other part names")
            expanded_names.add(expanded_name)
        cuts = raw.get("cuts", [])
        if not isinstance(cuts, list) or len(cuts) > 16:
            raise ValueError("cuts must contain at most 16 primitive cutters")
        normalized_cuts = []
        for cutter in cuts:
            if not isinstance(cutter, dict) or set(cutter) != {"operation", "parameters", "position", "rotation"}:
                raise ValueError("Each cutter requires operation, parameters, position and rotation")
            if cutter["operation"] not in CUTTER_KINDS:
                raise ValueError("Unsupported primitive cutter")
            if cutter["operation"] == "cylinder_row":
                cutter_count = cutter["parameters"].get("count", 0) if isinstance(cutter["parameters"], dict) else 0
                if type(cutter_count) is not int or cutter_count > 48:
                    raise ValueError("Pattern cutter supports up to 48 holes")
            # Reuse semantic checking without accepting nested executable recipes.
            cutter_part = {"name": "cutter", "operation": cutter["operation"],
                           "parameters": cutter["parameters"], "position": cutter["position"],
                           "rotation": cutter["rotation"], "color": [1, 1, 1, 1]}
            normalized = validate_cad({"name": "cutter_model", "units": "mm", "assumptions": [],
                                       "parts": [cutter_part]})["parts"][0]
            normalized_cuts.append({key: normalized[key] for key in cutter})
        part_result = {"name": part_name, "operation": operation, "parameters": p,
                      "position": _vector(raw["position"], 3, -MAX_DIMENSION, MAX_DIMENSION, "position"),
                      "rotation": _vector(raw["rotation"], 3, -360, 360, "rotation"),
                      "color": _vector(raw["color"], 4, 0, 1, "color")}
        if normalized_cuts:
            part_result["cuts"] = normalized_cuts
        parts.append(part_result)
    return {"name": name, "units": "mm", "assumptions": list(assumptions), "parts": parts}


@dataclass
class BuiltPart:
    name: str
    group: str
    operation: str
    shape: Any
    color: list[float]
    geometry_metadata: dict | None = None
    volume_integration: dict | None = None


def _blade(cq, p):
    section = [(0, 0), (.1, .6), (.35, 1), (.7, .6), (1, 0),
               (.7, -.6), (.35, -1), (.1, -.6)]
    wires = []
    for t in (0, 1 / 3, 2 / 3, 1):
        radius = p["root_radius"] + t * (p["tip_radius"] - p["root_radius"])
        chord = p["chord"] * (1 - .3 * t)
        angle = math.radians(p["twist_deg"] * t)
        vertices = []
        for u, v in section:
            axial, tangent = (u - .5) * chord, v * p["thickness"] * .5 * (1 - .25 * t)
            vertices.append(cq.Vector(tangent * math.cos(angle) + axial * math.sin(angle),
                                      radius,
                                      axial * math.cos(angle) - tangent * math.sin(angle) + p["sweep"] * t))
        wires.append(cq.Wire.makePolygon(vertices, close=True))
    return cq.Solid.makeLoft(wires, ruled=False)


def airfoil_section_coordinates(p, t):
    """Design-section control points shared by CAD lofts and 2D drawings."""
    samples = [(.5 - .5 * math.cos(math.pi * i / 20)) for i in range(21)]
    radius = p["root_radius"] + t * (p["tip_radius"] - p["root_radius"])
    chord = p["root_chord"] + (p["tip_chord"] - p["root_chord"]) * t
    angle = math.radians(p["stagger_root_deg"] + (p["stagger_tip_deg"] - p["stagger_root_deg"]) * t)
    ca, sa = math.cos(angle), math.sin(angle)
    def point(u, side):
        # Camber tangent rotates the local thickness normal with the chord.
        m = p["camber_ratio"]
        yc = 4 * m * u * (1 - u)
        dy = 4 * m * (1 - 2 * u)
        theta = math.atan(dy)
        yt = 5 * p["thickness_ratio"] * (.2969 * math.sqrt(u) - .126 * u - .3516 * u * u + .2843 * u ** 3 - .1015 * u ** 4)
        # Leave the leading edge singularity behind a tiny rounded nose.
        axial = (u - .5 - side * yt * math.sin(theta)) * chord
        tangent = (yc + side * yt * math.cos(theta)) * chord
        return (tangent * ca + axial * sa + p["lean"] * t * t,
                         radius,
                         axial * ca - tangent * sa + p["sweep"] * t * t)
    upper = [point(u, 1) for u in samples]
    lower = [point(u, -1) for u in reversed(samples)]
    return upper, lower


def _airfoil_blade(cq, p):
    """Loft closed cambered sections with independent spanwise stagger and sweep.

    A cosine-spaced NACA-like thickness law and parabolic camber line are
    illustrative geometric primitives. They do not constitute a designed or
    validated aerodynamic blade. Five radial sections retain true B-rep faces.
    The small finite trailing-edge thickness avoids degenerate export triangles.
    """
    wires = []
    for t in (0, .25, .5, .75, 1):
        up, low = airfoil_section_coordinates(p, t)
        upper = [cq.Vector(*v) for v in up]
        lower = [cq.Vector(*v) for v in low]
        edges = [cq.Edge.makeSpline(upper), cq.Edge.makeLine(upper[-1], lower[0]),
                 cq.Edge.makeSpline(lower)]
        # Both splines meet at the same leading-edge point.
        wires.append(cq.Wire.assembleEdges(edges))
    return cq.Solid.makeLoft(wires, ruled=False)


def build_cad(spec: dict) -> list[BuiltPart]:
    """Build independently named valid B-rep solids in millimetres."""
    import cadquery as cq
    validated = validate_cad(spec)
    accurate_mass=any(part["operation"] in AERO_OPERATIONS for part in validated["parts"])
    result = []
    for part in validated["parts"]:
        p, op = part["parameters"], part["operation"]
        geometry_metadata = None
        if op == "box":
            shape = cq.Workplane("XY").box(*p["size"]).val()
        elif op == "pipe":
            points = [cq.Vector(*v) for v in p["path"]]
            edge = cq.Edge.makeSpline(points) if len(points) > 2 else cq.Edge.makeLine(*points)
            wire = cq.Wire.assembleEdges([edge])
            plane = cq.Plane(origin=points[0], normal=edge.tangentAt(0))
            shape = cq.Workplane(plane).circle(p["radius"]).sweep(
                cq.Workplane().newObject([wire]), isFrenet=True, makeSolid=True).val()
        elif op == "cylinder":
            shape = cq.Solid.makeCylinder(p["radius"], p["height"])
        elif op in {"bolt_row", "nut_row"}:
            # Positive Z points towards the bolt head. The origin is its seat
            # (or the underside of the nut). The thread is a nominal cylinder.
            r = p["radius"]
            if op == "bolt_row":
                head = cq.Workplane("XY").polygon(6, 3.7*r).extrude(1.28*r)
                shank = cq.Workplane("XY").circle(r).extrude(-p["grip"]-2*r)
                body = head.union(shank)
            else:
                body = cq.Workplane("XY").polygon(6, 3.7*r).circle(r).extrude(-1.55*r)
            shape = body.val().translate((p["orbit_radius"], 0, 0))
        elif op == "cylinder_row":
            shape = cq.Solid.makeCylinder(p["radius"], p["height"]).translate((p["orbit_radius"], 0, 0))
        elif op == "cone":
            if abs(p["radius_bottom"] - p["radius_top"]) < 1e-9:
                shape = cq.Solid.makeCylinder(p["radius_bottom"], p["height"])
            else:
                shape = cq.Solid.makeCone(p["radius_bottom"], p["radius_top"], p["height"])
        elif op == "tube":
            shape = cq.Workplane("XY").circle(p["outer_radius"]).circle(p["inner_radius"]).extrude(p["height"]).val()
        elif op == "revolve":
            shape = cq.Workplane("XZ").polyline(p["profile"]).close().revolve(p["angle"], (0, 0), (0, 1)).val()
        elif op == "extrude":
            shape = cq.Workplane("XY").polyline(p["polygon"]).close().extrude(p["height"]).val()
        elif op == "profile_extrude":
            from .profile_geometry import extrude_profile
            shape = extrude_profile(p["outer"], p["holes"], p["height"])
        elif op == "airfoil_blade_row":
            shape = _airfoil_blade(cq, p)
        elif op == "radial_blade_row":
            from .radial_profile import build_polar_blade
            shape = build_polar_blade(cq, p)
        elif op in {"profiled_blade", "profiled_blade_row"}:
            from .blade_geometry import build_profiled_blade, attachment_metrics
            shape = build_profiled_blade(p)
            geometry_metadata = attachment_metrics(p)
        elif op == "aero_blisk":
            from .blade_geometry import build_aero_blisk
            shape, geometry_metadata = build_aero_blisk(p, with_metrics=True)
        elif op == "aero_disk":
            from .blade_geometry import build_disk
            shape = build_disk(p)
        else:
            shape = _blade(cq, p)
        for cutter in part.get("cuts", []):
            cutter_part = {"name": "cutter", "operation": cutter["operation"],
                           "parameters": cutter["parameters"], "position": cutter["position"],
                           "rotation": cutter["rotation"], "color": [1, 1, 1, 1]}
            tools = build_cad({"name": "cutter_model", "units": "mm", "assumptions": [],
                               "parts": [cutter_part]})
            tool = (tools[0].shape if len(tools) == 1 else cq.Compound.makeCompound([t.shape for t in tools]))
            previous_volume = shape.Volume()
            shape = shape.cut(tool)
            if shape.Volume() >= previous_volume - 1e-8:
                raise ValueError(f"{part['name']} cutter did not remove any material")
        mass=None
        if accurate_mass:
            from .blade_geometry import measure_volume
            cached=geometry_metadata.get("volume_integration") if geometry_metadata and not part.get("cuts") else None
            mass=cached if cached is not None else measure_volume(shape)
        if not shape.isValid() or len(shape.Solids()) != 1 or (mass["volume_mm3"] if mass else shape.Volume()) <= 1e-8:
            raise ValueError(f"{part['name']} did not produce one valid positive-volume solid")
        count = p["count"] if op in ARRAY_OPERATIONS else 1
        for index in range(count):
            instance = shape.rotate((0, 0, 0), (0, 0, 1), index * 360 / count) if count > 1 else shape
            for angle, axis in zip(part["rotation"], [(1, 0, 0), (0, 1, 0), (0, 0, 1)]):
                if angle:
                    instance = instance.rotate((0, 0, 0), axis, angle)
            instance = instance.translate(tuple(part["position"]))
            result.append(BuiltPart(f"{part['name']}_{index:03d}" if count > 1 else part["name"],
                                    part["name"], op, instance, part["color"], geometry_metadata, mass))
    return result


def _mesh(part: BuiltPart, tolerance: float) -> Any:
    import numpy as np
    import trimesh
    new_aero = part.operation in AERO_OPERATIONS
    if new_aero:
        from .blade_geometry import absolute_tessellation
        vertices, faces = absolute_tessellation(part.shape,tolerance,.15)
    else:
        vertices, faces = part.shape.tessellate(tolerance, 0.15)
    mesh = trimesh.Trimesh(vertices=np.array([[v.x, v.y, v.z] for v in vertices], dtype=float) / 1000,
                           faces=np.asarray(faces, dtype=np.int64), process=True, validate=True)
    if not mesh.is_watertight:
        raise ValueError(f"Tessellation of {part.name} is not watertight")
    # OCCT face triangulation orientation should agree with positive B-rep volume.
    if mesh.volume < 0:
        mesh.invert()
    return _finish_mesh(part, mesh, "absolute_mm" if new_aero else "relative")


def _axial_preview(part, recipe, tolerance):
    """Planar-ended, uncut coaxial surfaces have an analytic tessellation.

    Recover the exact end circles from the validated recipe. Keep at least
    OCCT's .15-radian sampling density, refine to the chord-error bound and
    reject any mismatch with the B-rep. All other surfaces use the kernel.
    """
    if (part.operation not in {"tube", "cylinder"} or recipe.get("cuts")
            or any(recipe["rotation"])):
        return None
    import numpy as np
    import trimesh

    p = recipe["parameters"]
    ri = p.get("inner_radius", 0.)
    ro = p.get("outer_radius", p.get("radius"))
    height = p["height"]
    x, y, z = recipe["position"]
    error = min(tolerance/ro, 1.)
    steps = 4*max(21, math.ceil(math.pi/(4*math.acos(1.-error))))
    if steps > 512:
        return None
    if ri:
        mesh = trimesh.creation.annulus(ri/1000, ro/1000, height=height/1000, sections=steps)
    else:
        mesh = trimesh.creation.cylinder(ro/1000, height=height/1000, sections=steps)
    mesh.apply_translation(np.array([x, y, z+height*.5])/1000)
    if not mesh.is_watertight or mesh.volume <= 0:
        return None
    return _finish_mesh(part, mesh, "analytic_mm")


def _finish_mesh(part, mesh, mode):
    import numpy as np
    import trimesh
    mesh.metadata["vertex_weld_tolerance_mm"] = .00001
    mesh.metadata["deflection_mode"] = mode
    rgba = np.rint(np.array(part.color) * 255).astype(np.uint8)
    mesh.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
        name=part.group, baseColorFactor=rgba, metallicFactor=.55, roughnessFactor=.4,
        alphaMode="BLEND" if part.color[3] < 1 else "OPAQUE", doubleSided=False))
    return mesh


def _sha(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _export_part_steps(parts, staging: Path, spec_sha256: str) -> None:
    from io import BytesIO
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    # Match CQ's exportStep defaults including p-curves and millimetres. Keep
    # only the current body's STEP in memory and hash the actual ZIP payload.
    def step_bytes(part):
        if not hasattr(STEPControl_Writer, "WriteStream"):
            # Older OCCT bindings only expose the path-based writer.
            step = staging / "part-writing.step"
            if part.shape.exportStep(str(step), unit="MM") != IFSelect_RetDone:
                raise ValueError(f"STEP export failed for part {part.name}")
            data = step.read_bytes()
            step.unlink()
            return data
        writer = STEPControl_Writer()
        Interface_Static.SetIVal_s("write.surfacecurve.mode", 1)
        Interface_Static.SetIVal_s("write.precision.mode", 0)
        Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
        Interface_Static.SetCVal_s("write.step.unit", "MM")
        stream = BytesIO()
        if (writer.Transfer(part.shape.wrapped, STEPControl_AsIs) != IFSelect_RetDone
                or writer.WriteStream(stream) != IFSelect_RetDone):
            raise ValueError(f"STEP export failed for part {part.name}")
        return stream.getvalue()

    entries = []
    with ZipFile(staging / "parts-step.zip", "w", ZIP_DEFLATED, compresslevel=3) as archive:
        for part in parts:
            entry = f"parts/{part.name}.step"
            data = step_bytes(part)
            archive.writestr(entry, data)
            entries.append({"name": part.name, "group": part.group, "path": entry,
                            "sha256": hashlib.sha256(data).hexdigest()})
        archive.writestr("index.json", json.dumps({"schema_version": 1, "units": "mm",
                         "coordinates": "assembly", "spec_sha256": spec_sha256, "parts": entries}, indent=2))


def _inertia_properties(shape):
    """Centroid and axisymmetric inertia per unit mass about the CAD Z axis (mm)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props)
    c, inertia, volume = props.CentreOfMass(), props.MatrixOfInertia(), props.Mass()
    if volume <= 0:
        raise ValueError("Invalid solid inertia integral.")
    # A complete blade row is circumferentially averaged about the shaft,
    # including each blade's offset. The axial offset is added by the FE stage.
    r2 = c.X()**2 + c.Y()**2
    return {"centroid_mm": [c.X(), c.Y(), c.Z()],
            "polar_per_mass_mm2": inertia.Value(3, 3)/volume + r2,
            "diametral_per_mass_mm2": ((inertia.Value(1, 1) + inertia.Value(2, 2))/volume + r2)/2}


def _row_preview(part, recipe, tolerance, masters):
    """Reuse tessellation only for exact Z patterns, in assembly coordinates.

    CAD instances, B-rep bounds, inertias and STEP roundtrips remain independent.
    A pre-tilted local axis cannot be reproduced by a world-Z rotation.
    """
    if part.operation not in ARRAY_OPERATIONS or any(recipe["rotation"][:2]):
        return _mesh(part, tolerance), tolerance, False
    if part.group not in masters:
        mesh = _mesh(part, tolerance)
        masters[part.group] = (mesh, tolerance)
        return mesh, tolerance, False
    import numpy as np
    mesh, tolerance = masters[part.group]
    index = int(part.name.rsplit("_", 1)[1])
    angle = math.tau*index/recipe["parameters"]["count"]
    c, s = math.cos(angle), math.sin(angle)
    matrix = np.eye(4)
    matrix[:2, :2] = [[c, -s], [s, c]]
    center = np.asarray(recipe["position"][:2])/1000  # GLB metres
    matrix[:2, 3] = center - matrix[:2, :2] @ center
    copy = mesh.copy().apply_transform(matrix)
    if not copy.is_watertight or copy.volume <= 0:
        raise ValueError(f"Invalid rotated mesh for {part.name}")
    return copy, tolerance, True


def export_cad(spec: dict, output_dir: str | Path, *, part_steps=False, parts_validator=None) -> dict[str, str]:
    """Atomically export STEP B-rep, metre-unit GLB, millimetre-unit STL, BOM and QA.

    STEP stores the named assembly with colours. The optional ZIP stores a true
    B-rep STEP for each named solid in assembly coordinates. JSON stores the
    editable recipe. STL combines the closed component meshes.
    """
    return _export_validated(validate_cad(spec), output_dir, part_steps=part_steps,
                             parts_validator=parts_validator)


def _export_validated(validated, output_dir, *, part_steps, parts_validator=None,
                      sections=None, details=None, progress=None):
    """Sections are only used for the built-in, separately validated civil assembly."""
    import cadquery as cq
    import numpy as np
    import trimesh
    notify = progress or (lambda text: None)
    payload = json.dumps(validated, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    variant = ("-parts" if part_steps else "") + ("-checked" if parts_validator is not None else "")
    snapshot = output / f"{validated['name']}-{digest[:16]}{variant}"
    filenames = {"model_json": "model.json", "step": "model.step", "glb": "model.glb",
                 "stl": "model.stl", "bom": "bom.json", "report": "validation.json"}
    if part_steps:
        filenames["parts_zip"] = "parts-step.zip"
    if snapshot.exists():
        if not (snapshot / "model.json").is_file() or (snapshot / "model.json").read_bytes() != payload:
            raise ValueError("Existing CAD snapshot has a mismatched recipe")
        try:
            report = json.loads((snapshot / "validation.json").read_text(encoding="utf-8"))
            if any(not (snapshot / filename).is_file() for filename in filenames.values()):
                raise ValueError("Incomplete CAD snapshot")
            expected_hashes = set(filenames.values()) - {"validation.json"}
            if set(report["sha256"]) != expected_hashes or report.get("spec_sha256") != digest:
                raise ValueError("CAD snapshot receipt does not match its files and recipe")
            if parts_validator is not None and not isinstance(report.get("assembly_geometry"), dict):
                raise ValueError("CAD snapshot is missing its assembly geometry checks")
            if any(_sha(snapshot / filename) != checksum for filename, checksum in report["sha256"].items()):
                raise ValueError("CAD snapshot checksum mismatch")
        except (KeyError, json.JSONDecodeError, OSError) as exc:
            raise ValueError("Invalid CAD snapshot receipt") from exc
        return {key: str(snapshot / filename) for key, filename in filenames.items()}
    if sections is None:
        parts = build_cad(validated)
    else:
        parts = []
        for block in sections:
            notify("生成" + block["name"] + " · 已建 " + str(len(parts)) + " 件")
            parts.extend(build_cad(block))
        if len(parts) != len({p.name for p in parts}) or set(details) != {p.group for p in parts}:
            raise ValueError("装配件名重复或总成明细不完整")
    assembly_geometry = parts_validator(parts) if parts_validator is not None else None
    assembly = cq.Assembly(name=validated["name"])
    scene, bom = trimesh.Scene(), []
    recipes = {recipe["name"]: recipe for recipe in validated["parts"]}
    mesh_masters = {}
    pattern_props = {}
    for n, part in enumerate(parts):
        if sections and n % 400 == 0:
            notify(f"核对实体与网格 {n} / {len(parts)}")
        assembly.add(part.shape, name=part.name, color=cq.Color(*part.color))
        bounds = part.shape.BoundingBox()
        # Relative linear tolerance limits preview complexity without altering STEP.
        tolerance = max(.02, min(bounds.xlen, bounds.ylen, bounds.zlen) * .01)
        if part.operation in {"profiled_blade", "profiled_blade_row", "aero_blisk"}:
            tolerance = min(tolerance, .06)
        recipe = recipes[part.group]
        mesh = _axial_preview(part, recipe, tolerance)
        expected = [[bounds.xmin,bounds.ymin,bounds.zmin],[bounds.xmax,bounds.ymax,bounds.zmax]]
        if mesh is None or not np.allclose(mesh.bounds * 1000, expected, atol=1e-5, rtol=0):
            mesh, tolerance, reused = _row_preview(part, recipe, tolerance, mesh_masters)
        else:
            reused = False
        scene.add_geometry(mesh, node_name=part.name, geom_name=part.name)
        if sections and reused and part.group in pattern_props:
            # Identical members undergo a rigid rotation about the same global Z axis.
            # Volume, area and circumferentially averaged inertia stay invariant.
            volume,area,props = pattern_props[part.group]
            theta = math.tau*int(part.name.rsplit("_",1)[1])/recipes[part.group]["parameters"]["count"]
            x,y,z = props["centroid_mm"]
            inertia = {**props, "centroid_mm":[x*math.cos(theta)-y*math.sin(theta),
                                                x*math.sin(theta)+y*math.cos(theta),z]}
        else:
            volume=part.volume_integration["volume_mm3"] if part.volume_integration else part.shape.Volume()
            area=part.shape.Area()
            inertia=_inertia_properties(part.shape)
            if sections and recipes[part.group]["position"][:2]==[0,0]:
                pattern_props[part.group]=(volume,area,inertia)
        bom.append({"name": part.name, "group": part.group, "operation": part.operation,
                    **(details[part.group] if details else {}),
                    "volume_mm3": volume,
                    **({"volume_integration":part.volume_integration} if part.volume_integration else {}),
                    "area_mm2": area,
                    "axial_inertia": inertia,
                    "bounds_mm": [[bounds.xmin, bounds.ymin, bounds.zmin],
                                  [bounds.xmax, bounds.ymax, bounds.zmax]],
                    "color": part.color, "solid_valid": part.shape.isValid(),
                    "preview_watertight": bool(mesh.is_watertight),
                    "preview_linear_tolerance_mm": tolerance,
                    "preview_rotated_instance": reused,
                    "preview_vertex_weld_tolerance_mm": mesh.metadata["vertex_weld_tolerance_mm"],
                    "preview_deflection_mode": mesh.metadata["deflection_mode"],
                    "preview_faces": len(mesh.faces),
                    **({"geometry_metadata": part.geometry_metadata} if part.geometry_metadata is not None else {})})
    staging = Path(tempfile.mkdtemp(prefix=".cad-", dir=output))
    try:
        (staging / "model.json").write_bytes(payload)
        # The documented metadata exporter retains explicit product names and
        # colours instead of depending on a CAD viewer's automatic node names.
        if sections:
            notify(f"导出整机 STEP · {len(parts)} 件")
        from cadquery.occ_impl.exporters.assembly import exportStepMeta
        if not exportStepMeta(assembly, str(staging / "model.step"), unit="MM"):
            raise ValueError("OpenCascade did not complete the STEP assembly export")
        # STEP re-import proves export integrity and checks each retained solid.
        if sections:
            notify("回读整机 STEP 并核对体积")
        imported = cq.importers.importStep(str(staging / "model.step"))
        solids = imported.solids().vals()
        if len(solids) != len(parts) or any(not s.isValid() for s in solids):
            raise ValueError("STEP round-trip lost or invalidated assembly solids")
        source_volume = sum(entry["volume_mm3"] for entry in bom)
        roundtrip_mass=[]
        if any(part.volume_integration for part in parts):
            from .blade_geometry import measure_volume
            roundtrip_mass=[measure_volume(s) for s in solids]
            roundtrip_volume=sum(row["volume_mm3"] for row in roundtrip_mass)
        else:
            roundtrip_values=[s.Volume() for s in solids]
            if any(value<=0 for value in roundtrip_values):
                raise ValueError("STEP round-trip produced nonpositive solid volume")
            roundtrip_volume=sum(roundtrip_values)
        if not math.isfinite(roundtrip_volume) or roundtrip_volume<=0:
            raise ValueError("STEP round-trip produced nonpositive volume")
        if not math.isclose(source_volume, roundtrip_volume, rel_tol=1e-6, abs_tol=.01):
            raise ValueError("STEP round-trip changed assembly volume")
        if sections:
            notify("写入全机三维模型和装配清单")
        (staging / "model.glb").write_bytes(scene.export(file_type="glb"))
        combined = trimesh.util.concatenate(tuple(scene.geometry.values()))
        combined.apply_scale(1000)
        (staging / "model.stl").write_bytes(combined.export(file_type="stl"))
        (staging / "bom.json").write_text(json.dumps({"units": "mm", "parts": bom}, indent=2), encoding="utf-8")
        loaded = trimesh.load(staging / "model.glb", force="scene")
        if len(loaded.geometry) != len(parts) or set(loaded.graph.nodes_geometry) != {part.name for part in parts}:
            raise ValueError("GLB round-trip changed the named parts")
        if part_steps:
            if sections:
                notify("逐件导出独立 STEP")
            _export_part_steps(parts, staging, digest)
        report = {"schema_version": 1, "model_name": validated["name"],
                  "spec_sha256": digest, "feature_count": len(validated["parts"]),
                  "solid_count": len(parts), "all_solids_valid": True,
                  "all_preview_meshes_watertight": True, "step_roundtrip_verified": True,
                  "step_roundtrip_solids": len(solids), "step_roundtrip_volume_mm3": roundtrip_volume,
                  "source_volume_mm3": source_volume, "glb_roundtrip_parts": len(loaded.geometry),
                  **({"individual_step_count": len(parts)} if part_steps else {}),
                  **({"assembly_geometry": assembly_geometry} if assembly_geometry is not None else {}),
                  **({"volume_integration":{"method":"adaptive_gauss_kronrod_bspline_spans",
                         "source":[part.volume_integration for part in parts],"step":roundtrip_mass,
                         "roundtrip_relative_tolerance":1e-6,"roundtrip_absolute_tolerance_mm3":.01}}
                     if roundtrip_mass else {}),
                  "glb_units": "m", "step_units": "mm", "stl_units": "mm",
                  "bounds_mm": (np.asarray(scene.bounds) * 1000).tolist(),
                  "cadquery_version": cq.__version__, "weights_updated": False,
                  "engineering_design_verified": False,
                  "assumptions": validated["assumptions"],
                  "limitations": ["Hidden geometry and absent dimensions are assumptions.",
                                  "Blade profiles are illustrative and have no aerodynamic validation.",
                                  "Assembly interference, tolerances, loads and manufacturing suitability are not certified."],
                  "sha256": {filename: _sha(staging / filename) for filename in filenames.values()
                             if filename != "validation.json"}}
        (staging / "validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            staging.rename(snapshot)
        except OSError:
            if not snapshot.exists():
                raise
            return _export_validated(validated, output, part_steps=part_steps, parts_validator=parts_validator,
                                     sections=sections, details=details, progress=progress)
    finally:
        if staging.exists():
            if staging.resolve().parent != output:
                raise ValueError("Refusing to remove a staging directory outside the export folder")
            shutil.rmtree(staging)
    return {key: str(snapshot / filename) for key, filename in filenames.items()}
