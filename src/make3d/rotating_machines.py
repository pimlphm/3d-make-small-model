"""Deterministic part layouts for non-aero-engine rotating machinery sketches."""

import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4

from .cad import NAME_PATTERN, export_cad, validate_cad


MACHINE_FAMILIES = {
    "industrial_gas_turbine": "工业燃气轮机",
    "centrifugal_pump": "离心泵",
    "centrifugal_compressor": "离心压缩机",
    "electric_motor": "电动机",
    "axial_fan": "轴流风机",
    "centrifugal_blower": "离心鼓风机",
    "crossflow_fan": "贯流风机",
    "steam_turbine": "蒸汽轮机",
    "turbocharger": "涡轮增压器",
    "v_belt_pulley": "V 带轮",
    "flywheel": "辐条飞轮",
    "pin_coupling": "弹性柱销联轴器",
}
_DEFAULT_SIZE = {
    "industrial_gas_turbine": (3200, 1160, .15),
    "centrifugal_pump": (560, 360, .12),
    "centrifugal_compressor": (960, 660, .13),
    "electric_motor": (460, 280, .18),
    "axial_fan": (520, 720, .12),
    "centrifugal_blower": (480, 500, .09),
    "crossflow_fan": (860, 180, .09),
    "steam_turbine": (2400, 1280, .16),
    "turbocharger": (210, 154, .09),
    "v_belt_pulley": (240, 250, .16),
    "flywheel": (360, 500, .115),
    "pin_coupling": (340, 230, .22),
}
_DIMENSION_RANGES = {"length": (60, 20000), "outer_diameter": (30, 14000),
                     "shaft_diameter": (2, 4000), "port_diameter": (4, 6000)}
_COUNT_RANGES = {"compressor_stages": (1, 12), "turbine_stages": (1, 6), "impeller_blades": (3, 36)}
_EXTRA_COUNTS = {"v_belt_pulley": {"belt_grooves": (1, 8)}, "flywheel": {"spokes": (3, 12)},
                 "pin_coupling": {"pins": (4, 12)}}
_RADIAL = {"centrifugal_pump", "centrifugal_compressor", "centrifugal_blower"}
_DEFAULT_COUNTS = {
    "industrial_gas_turbine": {"compressor_stages": 2, "turbine_stages": 2},
    "centrifugal_pump": {"impeller_blades": 7},
    "centrifugal_compressor": {"compressor_stages": 1, "impeller_blades": 12},
    "electric_motor": {},
    "axial_fan": {"impeller_blades": 9},
    "centrifugal_blower": {"impeller_blades": 12},
    "crossflow_fan": {"impeller_blades": 30},
    "steam_turbine": {"turbine_stages": 4},
    "turbocharger": {"impeller_blades": 8},
    "v_belt_pulley": {"belt_grooves": 3},
    "flywheel": {"spokes": 6},
    "pin_coupling": {"pins": 6},
}
_SHELL = [.32, .52, .64, .36]
_ROTOR = [.79, .52, .20, 1]
_BLADE = [.85, .68, .37, 1]
_STATIONARY = [.39, .61, .72, 1]
_BEARING = [.60, .66, .68, 1]
_HOT = [.75, .35, .23, 1]
_COPPER = [.83, .42, .23, 1]


def _object(properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _nullable_fields(ranges, kind):
    return _object({name: {"anyOf": [{"type": kind, "minimum": low, "maximum": high}, {"type": "null"}]}
                    for name, (low, high) in ranges.items()})


MACHINE_SCHEMA = _object({
    "name": {"type": "string", "pattern": NAME_PATTERN},
    "family": {"type": "string", "enum": list(MACHINE_FAMILIES)},
    "dimensions_mm": _nullable_fields(_DIMENSION_RANGES, "number"),
    "counts": _nullable_fields(_COUNT_RANGES, "integer"),
    "observations": {"type": "array", "maxItems": 8, "items": {"type": "string", "minLength": 1, "maxLength": 220}},
})


def machine_schema(family):
    """Constrain vision extraction to applicable fields for a single machine."""
    import copy
    if family not in MACHINE_FAMILIES:
        raise ValueError("未知旋转机械类别")
    schema=copy.deepcopy(MACHINE_SCHEMA)
    props=schema["properties"]
    props["family"]["enum"]=[family]
    limits={**_COUNT_RANGES, **_EXTRA_COUNTS.get(family,{})}
    props["counts"]=_nullable_fields(limits,"integer")
    for field in limits.keys()-_DEFAULT_COUNTS[family].keys():
        props["counts"]["properties"][field]={"type":"null"}
    if family not in _RADIAL:
        props["dimensions_mm"]["properties"]["port_diameter"]={"type":"null"}
    return schema


def template_recipe(family):
    schema=machine_schema(family)["properties"]
    empty=lambda field: dict.fromkeys(schema[field]["required"])
    return {"name":family, "family":family, "dimensions_mm":empty("dimensions_mm"),
            "counts":empty("counts"), "observations":[]}


def _checked_fields(value, ranges, *, integer):
    if not isinstance(value, dict) or set(value) != set(ranges):
        raise ValueError("机械草图参数必须包含约定字段，未知项请用 null。")
    result = {}
    for key, (low, high) in ranges.items():
        field = value[key]
        if field is not None:
            valid_type = type(field) is int if integer else type(field) in (int, float)
            if not valid_type or not low <= field <= high or not math.isfinite(field):
                raise ValueError(f"{key} 必须在 {low} 至 {high} 范围内。")
        result[key] = field
    return result


def validate_machine_recipe(recipe):
    """Check observed values independently of missing-value template completion."""
    if not isinstance(recipe, dict) or set(recipe) != set(MACHINE_SCHEMA["required"]):
        raise ValueError("机械草图配方字段不完整。")
    family, name = recipe["family"], recipe["name"]
    if not isinstance(family, str) or family not in MACHINE_FAMILIES:
        raise ValueError("该机械类别没有对应的参数化装配模板。")
    if not isinstance(name, str) or not re.fullmatch(NAME_PATTERN, name):
        raise ValueError("机械名称需要以英文字母开头，可包含字母、数字、短横线或下划线。")
    dimensions = _checked_fields(recipe["dimensions_mm"], _DIMENSION_RANGES, integer=False)
    extra=_EXTRA_COUNTS.get(family,{})
    fields=recipe["counts"]
    if extra and isinstance(fields,dict):
        fields={**dict.fromkeys(extra),**fields}
    counts = _checked_fields(fields, {**_COUNT_RANGES,**extra}, integer=True)
    notes = recipe["observations"]
    if (not isinstance(notes, list) or len(notes) > 8 or
            any(not isinstance(note, str) or not note.strip() or len(note) > 220 for note in notes)):
        raise ValueError("草图观察记录最多八条，每条不超过 220 个字符。")
    relevant_counts = _DEFAULT_COUNTS[family]
    if any(count is not None and key not in relevant_counts for key, count in counts.items()):
        raise ValueError("记录的级数或叶片数量与所选设备类别不匹配。")
    if family == "centrifugal_compressor" and counts["compressor_stages"] not in (None, 1):
        raise ValueError("离心压缩机模板覆盖单级，草图中明确的多级布局需要独立设计。")
    if family not in _RADIAL and dimensions["port_diameter"] is not None:
        raise ValueError("当前类别没有可独立映射接管口径的位置。")
    return {"family": family, "name": name, "dimensions_mm": dimensions,
            "counts": counts, "observations": [note.strip() for note in notes]}


def _complete(recipe):
    family = recipe["family"]
    supplied = recipe["dimensions_mm"]
    base_length, base_diameter, shaft_fraction = _DEFAULT_SIZE[family]
    length, diameter = supplied["length"], supplied["outer_diameter"]
    shaft, port = supplied["shaft_diameter"], supplied["port_diameter"]
    ratio = base_length / base_diameter
    if diameter is None:
        low, high = _DIMENSION_RANGES["outer_diameter"]
        diameter = min(high, max(low, length / ratio if length is not None else base_diameter,
                                 (shaft or 0) / (.38 if family == "electric_motor" else .22),
                                 (port or 0) / .29))
    if length is None:
        low, high = _DIMENSION_RANGES["length"]
        length = min(high, max(low, diameter * ratio, (port or 0) / .26))
    if shaft is None:
        shaft = min(diameter * shaft_fraction, port - .038*diameter) if port else diameter * shaft_fraction
        low, high = _DIMENSION_RANGES["shaft_diameter"]
        shaft = min(high, max(low, shaft))
    if family in _RADIAL and port is None:
        available = min(.37*diameter, .29*length, _DIMENSION_RANGES["port_diameter"][1])
        port = min(max(diameter*.24, shaft + .045*diameter), available)
    dimensions = {"length": length, "outer_diameter": diameter, "shaft_diameter": shaft, "port_diameter": port}
    _checked_fields(dimensions, _DIMENSION_RANGES, integer=False)
    min_ratio = {"industrial_gas_turbine": 1.25, "electric_motor": .55, "axial_fan": .35,
                 "centrifugal_blower":.50, "crossflow_fan":1.50, "steam_turbine":1.25,
                 "turbocharger":1., "v_belt_pulley":.35, "flywheel":.25, "pin_coupling":.70}.get(family,.80)
    max_shaft_ratio = .44 if family == "electric_motor" else .28
    if not min_ratio <= length/diameter <= 9 or shaft/diameter > max_shaft_ratio:
        raise ValueError("标注尺寸超出该机型装配的轴径或长径比范围。")
    if port is not None and not shaft + .025*diameter < port <= min(.37*diameter, .29*length):
        raise ValueError("接管口径、轴径和壳体尺寸不足以留出流道及侧向出口空间。")
    preset = _DEFAULT_COUNTS[family]
    counts = {key: item if item is not None else preset.get(key) for key, item in recipe["counts"].items()}
    return dimensions, counts


class _Layout:
    """Accumulate distinct CAD parts and retain display groups and rotation roles."""

    def __init__(self, dimensions):
        self.length = dimensions["length"]
        self.radius = dimensions["outer_diameter"]/2
        self.shaft = dimensions["shaft_diameter"]/2
        self.port = dimensions["port_diameter"]/2 if dimensions["port_diameter"] else None
        self.parts = []
        self.components = []
        self.clearance = {}

    def add(self, name, label, operation, params, z, color, *, rotating=False, x=0, y=0,
            rotation=(0, 0, 0), cuts=None):
        spec = {"name": name, "operation": operation, "parameters": params, "position": [x, y, z],
                "rotation": list(rotation), "color": color}
        if cuts:
            spec["cuts"] = cuts
        self.parts.append(spec)
        self.components.append({"id": name, "label": label, "role": "rotating" if rotating else "stationary",
                                "count": params.get("count", 1)})

    def tube(self, name, label, outer, inner, z, length, color, **kwargs):
        self.add(name, label, "tube", {"outer_radius": outer, "inner_radius": inner, "height": length},
                 z, color, **kwargs)

    def drive_shaft(self, start=0):
        self.add("main_shaft", "主轴", "cylinder", {"radius": self.shaft, "height": self.length-start},
                 start, _ROTOR, rotating=True)

    def bearing(self, label, start, height, *, span_fraction=.13):
        width = self.radius * span_fraction
        shaft = self.shaft
        end = "前端" if label == "front" else "后端"
        self.tube(f"{label}_bearing_inner_race", f"{end}轴承内圈", shaft + width*.36, shaft,
                  start, height, _BEARING, rotating=True)
        self.tube(f"{label}_bearing_outer_race", f"{end}轴承外圈", shaft + width, shaft + width*.56,
                  start, height, _BEARING)
        # A roller is neither rigidly attached to the shaft nor a welded
        # bridge between races. Its two nominal contacts are lines, not faces.
        self.add(f"{label}_bearing_rollers", f"{end}圆柱滚子", "cylinder_row",
                 {"orbit_radius": shaft + width*.46, "radius": width*.10,
                  "height": .76*height, "count": 12}, start+.12*height, _BEARING)
        self.components[-1]["rolling_between"] = [
            f"{label}_bearing_inner_race", f"{label}_bearing_outer_race"]
        self.clearance[f"{label}_bearing_race_gap"] = width*.20
        return shaft + width


def _rectangular_strut(radius_low, radius_high, width, angle):
    c, s = math.cos(angle), math.sin(angle)
    return [[r*c-t*s, r*s+t*c] for r, t in [(radius_low, -width/2), (radius_high, -width/2),
                                           (radius_high, width/2), (radius_low, width/2)]]


def _jacket(inner, outer, height, z):
    return {"operation": "tube", "parameters": {"outer_radius": outer, "inner_radius": inner, "height": height},
            "position": [0, 0, z], "rotation": [0, 0, 0]}


def _seated_strut(layout, name, label, seat, bore, width, angle, z, height):
    # Intersect a prismatic rib with the annulus in part coordinates. The same
    # two cylinders define the opposing housing and barrel seats.
    pad = width/3
    layout.add(name, label, "extrude", {"height": height,
               "polygon": _rectangular_strut(seat-pad, bore+pad, width, angle)}, z, _STATIONARY,
               cuts=[_cylinder_cut(seat, 1.2*height, (0, 0, -.1*height)),
                     _jacket(bore, bore+2*width, 1.2*height, -.1*height)])


def _bores(orbit, radius, start, depth, count=8):
    return {"operation": "cylinder_row", "parameters": {"orbit_radius": orbit, "radius": radius,
            "height": depth, "count": count}, "position": [0, 0, start], "rotation": [0, 0, 0]}


def _ties(layout, name, label, orbit, radius, start, end, count=8):
    pattern = {"orbit_radius": orbit, "radius": radius, "count": count}
    layout.add(name+"_bolts", label+"贯穿螺栓", "bolt_row", {**pattern, "grip": end-start}, end, _BEARING)
    layout.add(name+"_nuts", label+"锁紧螺母", "nut_row", pattern, start, [.31,.36,.4,1])


def _axial_stages(layout, prefix, start, stop, stages, *, rotor_tip, blade_count):
    r, s, l = layout.radius, layout.shaft, layout.length
    pitch = (stop-start)*l/stages
    compressor = prefix == "compressor"
    sign = 1 if compressor else -1
    for i in range(stages):
        fraction = i/max(1, stages-1)
        root = r*(.42+.21*fraction if compressor else .625-.18*fraction)
        count = blade_count + round(8*fraction)
        name = f"{prefix}_{i+1:02d}"
        center = start*l + (i+.30)*pitch
        axial = min(.355*pitch, .165*r)
        angle = 39 if compressor else 36
        chord = axial/math.cos(math.radians(angle))
        half = .565*axial
        section = [[s, -half], [.78*root, -half], [.83*root, -.52*half],
                   [.89*root, -.52*half], [.93*root, -half], [root, -half]]
        layout.add(name+"_disk", f"{name} 轮盘", "revolve",
                   {"profile": section + [[x, -z] for x, z in reversed(section)], "angle": 360},
                   center, _ROTOR, rotating=True)
        params, cuts = _seated_airfoil(root, rotor_tip, chord, chord*1.06,
                        (sign*angle, sign*(62 if compressor else 54)), .053*axial,
                        .105*(rotor_tip-root)*sign, count, camber=sign*(.072 if compressor else .112),
                        thickness=.096 if compressor else .12)
        phase = (i*.38 % 1)*360/count
        layout.add(name+"_rotor_blade", f"{name} 动叶", "airfoil_blade_row", params, center,
                   _BLADE, rotating=True, cuts=cuts, rotation=(0, 0, phase))
        stator_z = start*l + (i+.76)*pitch
        layout.tube(name+"_stator_ring", f"{name} 静叶外环", .948*r, .898*r,
                    stator_z-axial*.55, axial*1.1, _STATIONARY)
        guide, _ = _seated_airfoil(root+.042*r, .898*r, axial*.87, axial*.77,
                                    (-31*sign, -18*sign), 0, 0, count+3,
                                    camber=-sign*.078, thickness=.11)
        guide["root_radius"] = root+.042*r
        guide["tip_radius"] = .908*r
        layout.add(name+"_stator_vane", f"{name} 导向静叶", "airfoil_blade_row",
                   guide, stator_z, _STATIONARY, cuts=[_jacket(.898*r, r, 2*axial, -axial)])


def _gas_turbine(layout, counts):
    l, r, s = layout.length, layout.radius, layout.shaft
    layout.drive_shaft()
    layout.tube("outer_casing", "工业燃气轮机机匣", r, .948*r, 0, l, _SHELL)
    for prefix, location in (("front", .045), ("rear", .915)):
        z = location*l
        outer = layout.bearing(prefix, z, .035*l)
        layout.tube(prefix+"_bearing_housing", "轴承座", outer+.027*r, outer, z, .035*l, _STATIONARY)
        layout.tube(prefix+"_mount", "承力安装法兰", 1.09*r, r, z, .035*l, _STATIONARY,
                    cuts=[_bores(1.047*r, .014*r, -.003*l, .041*l, 12)])
        for i in range(4):
            _seated_strut(layout, f"{prefix}_bearing_strut_{i+1}", "轴承径向支撑",
                          outer+.027*r, .948*r, .038*r, math.pi*i/2, z, .035*l)
    _axial_stages(layout, "compressor", .105, .387, counts["compressor_stages"], rotor_tip=.870*r, blade_count=26)
    _axial_stages(layout, "power_turbine", .630, .883, counts["turbine_stages"], rotor_tip=.865*r, blade_count=22)
    layout.tube("combustor_outer_liner", "燃烧室外衬", .861*r, .833*r, .420*l, .174*l, _HOT)
    liner = max(.392*r, s+.07*r)
    layout.tube("combustor_inner_liner", "燃烧室内衬", liner, liner-.026*r, .420*l, .174*l, _HOT)
    layout.tube("combustor_dome", "燃烧室带孔头部连接环", .948*r, liner-.026*r, .408*l,
                .012*l, _HOT, cuts=[_bores(.605*r, .119*r, -.002*l, .016*l, 12)])
    layout.tube("exhaust_diffuser_ring", "排气扩压短节", .948*r, .906*r, .962*l, .038*l, _STATIONARY)
    layout.clearance["nominal_rotor_tip_to_stator_ring_radial"] = .028*r


def _curved_vane(r0, r1, angle, sweep, thickness):
    """A closed, finite-thickness backward-curved arc in the impeller plane."""
    radii = [r0 + (r1-r0)*i/10 for i in range(11)]
    station = [(rad, angle-sweep*(i/10)**1.2) for i, rad in enumerate(radii)]
    sides = [[rad*math.cos(a+sign*thickness/(2*rad)), rad*math.sin(a+sign*thickness/(2*rad))]
             for seq, sign in ((station, -1), (reversed(station), 1)) for rad, a in seq]
    return sides


def _cylinder_cut(radius, height, position, rotation=(0, 0, 0)):
    return {"operation": "cylinder", "parameters": {"radius": radius, "height": height},
            "position": list(position), "rotation": list(rotation)}


def _radial_machine(layout, count, *, compressor):
    l, r, s, p = layout.length, layout.radius, layout.shaft, layout.port
    layout.drive_shaft(.503*l)
    tube_wall = .025*r
    sleeve_radius = p+tube_wall
    sleeve_start = .78*r
    outlet_center = .475*l
    shell_start = .175*l
    wall_start = shell_start + .035*l
    shell_height = .645*l-wall_start
    casing = "discharge_casing" if compressor else "volute_casing"
    casing_name = "排气集流壳体" if compressor else "偏心集流壳体"
    layout.add(casing, casing_name, "cylinder", {"radius": r, "height": shell_height}, wall_start, _SHELL,
               cuts=[_cylinder_cut(.913*r, shell_height+2*tube_wall, (.045*r, 0, -tube_wall)),
                     _cylinder_cut(p, .72*r, (.66*r, 0, outlet_center-wall_start), (0, 90, 0))])
    layout.tube("inlet_nozzle", "轴向吸入口", sleeve_radius, p, 0, shell_start, _STATIONARY)
    layout.tube("inlet_cover", "前端进液盖" if not compressor else "进气端盖", r, p,
                shell_start, .035*l, _STATIONARY)
    layout.tube("outlet_nozzle", "侧向排出口", sleeve_radius, p, outlet_center,
                1.32*r-sleeve_start, _STATIONARY, x=sleeve_start, rotation=(0, 90, 0),
                cuts=[_cylinder_cut(r, 2.4*sleeve_radius, (-1.2*sleeve_radius,0,-sleeve_start), (0,90,0))])
    for port_id, title, z, x, rotation in (("inlet", "进口", 0, 0, (0,0,0)),
                                          ("outlet", "出口", outlet_center, 1.27*r, (0,90,0))):
        layout.tube(port_id+"_flange", title+"接管法兰", sleeve_radius+.086*r, sleeve_radius, z,
                    .05*r, _STATIONARY, x=x, rotation=rotation,
                    cuts=[_bores(sleeve_radius+.043*r, .016*r, -.01*r, .07*r)])
    clearance = .009*r
    seat = max((s+.13*r)+.024*r, .405*r)
    layout.tube("back_cover", "后端密封盖", r, s+clearance, .645*l, .045*l, _STATIONARY,
                cuts=[_bores(seat+.081*r,.014*r,-.01*l,.065*l)])
    backplate_z = .505*l
    layout.tube("impeller_backplate", "叶轮后盘", .783*r, s, backplate_z, .035*l, _ROTOR, rotating=True)
    eye = max(s+.021*r, .87*p, .255*r)
    blade_start = .445*l
    for i in range(count):
        angle = math.tau*i/count
        layout.add(f"impeller_blade_{i+1:02d}", f"后弯叶轮叶片 {i+1}", "extrude",
                   {"polygon": _curved_vane(eye, .779*r, angle, .69 if compressor else .53, .023*r),
                    "height": backplate_z-blade_start}, blade_start, _BLADE, rotating=True)
    if not compressor:
        layout.tube("impeller_shroud", "闭式叶轮前盖", .783*r, eye, .426*l, blade_start-.426*l,
                    _ROTOR, rotating=True)
    diffusers = 12 if compressor else 9
    layout.tube("diffuser_backplate", "扩压器外环基座", .856*r, .804*r, backplate_z, .026*l, _STATIONARY)
    for i in range(diffusers):
        angle = math.tau*(i+.35)/diffusers
        layout.add(f"diffuser_vane_{i+1:02d}", f"扩压导叶 {i+1}", "extrude",
                   {"polygon": _curved_vane(.805*r, .858*r, angle, .28, .015*r),
                    "height": backplate_z-blade_start}, blade_start, _STATIONARY)
    layout.tube("diffuser_pilot", "扩压器后盖定位筒", .848*r, .816*r, .531*l, .114*l, _STATIONARY)
    layout.tube("bearing_carrier", "双轴承座整体连接筒", seat+.038*r, seat, .69*l, .26*l, _SHELL)
    layout.tube("carrier_flange", "轴承座安装法兰", seat+.122*r, seat+.038*r, .69*l,
                .025*l, _STATIONARY, cuts=[_bores(seat+.081*r,.014*r,-.01*l,.05*l)])
    _ties(layout, "carrier", "轴承座法兰", seat+.081*r, .012*r, .645*l, .715*l)
    for prefix, z in (("front", .721*l), ("rear", .903*l)):
        outside = layout.bearing(prefix, z, .047*l)
        layout.tube(prefix+"_bearing_housing", "轴承座", max(outside+.024*r, .405*r), outside,
                    z, .047*l, _SHELL)
    layout.clearance["nominal_impeller_to_diffuser_radial"] = .021*r
    layout.clearance["shaft_to_back_cover_radial"] = clearance


def _motor(layout):
    l, r, s = layout.length, layout.radius, layout.shaft
    layout.drive_shaft()
    bolt_circle = .972*r
    drill = _bores(bolt_circle, .011*r, -.02*l, .8*l)
    layout.tube("motor_casing", "电机机座", r, .945*r, .163*l, .671*l, _SHELL, cuts=[drill])
    rotor = .596*r
    gap = .009*r
    stack_start, stack_height = .278*l, .444*l
    layout.tube("rotor_lamination_stack", "转子叠片芯", rotor, s, stack_start, stack_height, _ROTOR, rotating=True)
    slot_radius, slot_center = .055*r, .770*r
    slots = 8
    cuts = [_cylinder_cut(slot_radius, stack_height+.02*l,
                          (slot_center*math.cos(math.tau*i/slots), slot_center*math.sin(math.tau*i/slots), -.01*l))
            for i in range(slots)]
    layout.tube("stator_lamination_stack", "带绕组槽的定子铁芯", .945*r, rotor+gap,
                stack_start, stack_height, _STATIONARY, cuts=cuts)
    layout.add("stator_winding", "定子绕组槽内几何包络", "cylinder_row",
               {"radius": .049*r, "height": .538*l, "orbit_radius": slot_center, "count": slots},
               .231*l, _COPPER)
    for i in range(slots):
        phi = math.tau*i/slots
        layout.tube(f"slot_liner_{i+1:02d}", "绕组绝缘槽衬", slot_radius, .049*r, stack_start,
                    stack_height, [.74,.56,.32,1], x=slot_center*math.cos(phi), y=slot_center*math.sin(phi))
    _ties(layout, "motor", "机座端盖", bolt_circle, .009*r, .120*l, .877*l)
    for prefix, z in (("front", .120*l), ("rear", .834*l)):
        outside = layout.bearing(prefix, z, .043*l)
        layout.tube(prefix+"_mount", "机座安装法兰", 1.105*r, r,
                    (.196 if prefix=="front" else .766)*l, .036*l, _STATIONARY,
                    cuts=[_bores(1.055*r, .018*r, -.005*l, .046*l, 8)])
        cover = "前端盖" if prefix == "front" else "后端盖"
        layout.tube(prefix+"_end_cover", cover, r, outside, z, .043*l, _STATIONARY, cuts=[drill])
    layout.add("terminal_saddle", "接线盒曲面安装座", "box", {"size": [.48*r,.16*r,.17*l]},
               .51*l, _STATIONARY, y=.97*r, cuts=[_cylinder_cut(r,.2*l,(0,-.97*r,-.1*l))])
    layout.add("terminal_box", "接线盒", "box", {"size": [.54*r, .18*r, .2*l]},
               .51*l, _STATIONARY, y=1.14*r)
    layout.add("terminal_lid", "接线盒盖", "box", {"size": [.56*r, .027*r, .21*l]},
               .51*l, _BEARING, y=1.2435*r)
    layout.clearance["rotor_to_stator_air_gap_radial"] = gap
    layout.clearance["winding_to_slot_radial"] = .006*r


def _seated_airfoil(root, tip, root_chord, tip_chord, angles, sweep, lean, count,
                    *, camber=.065, thickness=.091):
    """Loft past the seat, then trim to a common cylindrical hub in local coordinates.

    The existing airfoil primitive lies in tangent planes. Account for the
    tangential reach of the twisted tip when prescribing the circumscribed
    radius, including the spanwise displacement of the stacking line.
    """
    root_extent = root_chord*(.50*abs(math.sin(math.radians(angles[0])))+.11)
    tip_extent = abs(lean) + .50*tip_chord*abs(math.sin(math.radians(angles[1])))
    stock_y = math.sqrt(root*root-root_extent*root_extent)-.002*root
    tip_y = math.sqrt(tip*tip-tip_extent*tip_extent)
    half = max(root_chord, tip_chord)+abs(sweep)
    cut = _cylinder_cut(root, 2*half, (0, 0, -half))
    return {"root_radius": stock_y, "tip_radius": tip_y,
            "root_chord": root_chord, "tip_chord": tip_chord,
            "thickness_ratio": thickness, "camber_ratio": camber,
            "stagger_root_deg": angles[0], "stagger_tip_deg": angles[1],
            "sweep": sweep, "lean": lean, "count": count}, [cut]


def _axial_fan(layout, count):
    length, radius, shaft = layout.length, layout.radius, layout.shaft
    layout.drive_shaft()
    bore = .947*radius
    ring_width = .035*length
    layout.tube("fan_casing", "风筒机壳", radius, bore, ring_width, length-2*ring_width, _SHELL)
    layout.tube("inlet_flange", "进气口法兰环", radius, .938*radius, 0, ring_width, _STATIONARY,
                cuts=[_bores(.969*radius, .012*radius, -ring_width, 3*ring_width, 12)])
    layout.tube("outlet_flange", "出气口法兰环", radius, .938*radius, length-ring_width, ring_width, _STATIONARY,
                cuts=[_bores(.969*radius, .012*radius, -ring_width, 3*ring_width, 12)])

    root = max(.322*radius, shaft+.096*radius)
    tip = .912*radius
    pitch = math.tau*root/count
    chord = min(.319*length, .349*radius, 1.48*pitch)
    tip_chord = min(1.57*chord, .495*radius)
    row_z = .48*length
    half = .535*chord
    nose = min(.069*length, .148*radius)
    hub = [[shaft, -half-nose], [shaft+.33*(root-shaft), -half-nose],
           [shaft+.64*(root-shaft), -half-.77*nose], [.967*root, -half-.28*nose],
           [root, -half], [root, half], [.943*root, half+.31*nose],
           [shaft+.36*(root-shaft), half+.97*nose], [shaft, half+.97*nose]]
    layout.add("fan_wheel_hub", "叶轮轮毂", "revolve", {"profile": hub, "angle": 360},
               row_z, _ROTOR, rotating=True)
    params, cuts = _seated_airfoil(root, tip, chord, tip_chord, (29, 65),
                                   .148*chord, .235*(tip-root), count, camber=.079)
    layout.add("fan_rotor", "扭转后掠轴流叶片", "airfoil_blade_row", params, row_z,
               _BLADE, rotating=True, cuts=cuts)

    for side, start in (("front", .145*length), ("rear", .786*length)):
        height = .072*length
        race = layout.bearing(side, start, height, span_fraction=.115)
        support_outer = max(.258*radius, race+.028*radius)
        layout.tube(side+"_bearing_housing", "轴承套座", support_outer, race, start, height, _STATIONARY)
        for index in range(4):
            _seated_strut(layout, f"{side}_support_strut_{index+1}", "风筒径向支架",
                          support_outer, bore, .052*radius, math.pi*index/2, start, height)
    layout.clearance["nominal_fan_tip_to_duct_radial"] = bore-tip


def _parameter_basis(source, completed):
    return {key: "annotation" if source[key] is not None else "template" if value is not None else "not_applicable"
            for key, value in completed.items()}


def compile_rotating_machine(recipe):
    """Expand a compact visual recipe into editable parts and a data-provenance report."""
    recipe = validate_machine_recipe(recipe)
    family = recipe["family"]
    dimensions, counts = _complete(recipe)
    layout = _Layout(dimensions)
    if family == "industrial_gas_turbine":
        _gas_turbine(layout, counts)
        scope = ["工业轴流压气机及动力涡轮均逐级展开为轮盘、动叶、导叶及外环。燃烧室包含内外衬。",
                 "图纸未注明的叶型、每级叶片数及级间距离采用模板参数。"]
    elif family in {"steam_turbine", "turbocharger"}:
        from .powertrains import steam_turbine, turbocharger
        scope = (steam_turbine if family=="steam_turbine" else turbocharger)(layout,counts)
    elif family in {"centrifugal_blower", "crossflow_fan"}:
        from .blowers import centrifugal_blower, crossflow_fan
        scope = (centrifugal_blower if family=="centrifugal_blower" else crossflow_fan)(layout,counts)
    elif family in _EXTRA_COUNTS:
        from .transmission import v_belt_pulley, flywheel, pin_coupling
        scope = {"v_belt_pulley":v_belt_pulley, "flywheel":flywheel, "pin_coupling":pin_coupling}[family](layout,counts)
    elif family in _RADIAL:
        _radial_machine(layout, counts["impeller_blades"], compressor=family == "centrifugal_compressor")
        scope = ["离心叶片在垂直于主轴的平面内向外后弯。轴向入口、侧向出口和扩压导叶均独立建模。",
                 "轴向进气/进液口和侧出口使用同一标注接管口径，壳体用偏心集流腔作几何概念。"]
    elif family == "axial_fan":
        _axial_fan(layout, counts["impeller_blades"])
        scope = ["风筒、口部环、轮毂、独立叶片、主轴和轴承支架为单级轴流风机概念布局。",
                 "叶片用沿半径变化的弯度翼型截面放样，根尖安装角之差形成扭转。impeller_blades 字段记录风机叶片数。",
                 "弦长、安装角和翼型是模板参数。标注风量、压力与噪声需要独立选型及测试依据。"]
    else:
        _motor(layout)
        scope = ["气隙、定转子、绕组槽、端盖及轴承分别建模。圆柱表示绕组槽内几何包络。",
                 "电磁参数、线圈接法、绝缘和材料信息待工程设计提供。"]
    if any(not math.isfinite(gap) or gap <= 0 for gap in layout.clearance.values()):
        raise ValueError("装配所需间隙不满足模板边界。")
    assumptions = ["模板补全缺失尺寸和不可见部件。报告逐项列出草图标注和模板来源。",
                   "模型长度沿主轴计。壳体名义外径独立于侧接管与外部附件。",
                   "轴承用内外圈和圆柱滚子表示名义线接触。滚子按安装位置显示，不并入主轴惯量。保持架、预紧和刚度待核。",
                   "螺纹按公称包络简化，未求解齿形、预紧与摩擦。部件几何接触不等同于强度校核。",
                   "模型用于结构与附件布置复核。额定性能、材料强度和制造公差需要结合工程资料验证。", *scope]
    spec = validate_cad({"name": recipe["name"], "units": "mm", "assumptions": assumptions, "parts": layout.parts})
    report = {"schema_version": 1, "family": family, "family_label": MACHINE_FAMILIES[family],
              "dimensions_mm": dimensions, "counts": counts, "components": layout.components,
              "parameter_basis": {"dimensions_mm": _parameter_basis(recipe["dimensions_mm"], dimensions),
                                  "counts": _parameter_basis(recipe["counts"], counts)},
              "observations": recipe["observations"], "assumptions": assumptions,
              "clearance_mm": layout.clearance, "engineering_design_verified": False}
    return spec, report


def _bounds(shape):
    box = shape.BoundingBox()
    return ((box.xmin, box.xmax), (box.ymin, box.ymax), (box.zmin, box.zmax))


def _check_running_clearance(parts, report):
    roles = {component["id"]: component["role"] for component in report["components"]}
    anticipated = sum(component["count"] for component in report["components"])
    if len(parts) != anticipated or len({part.name for part in parts}) != anticipated:
        raise ValueError("装配缺少预期的独立实体或实体名称重复。")
    rotor = [(part, _bounds(part.shape)) for part in parts if roles[part.group] == "rotating"]
    stator = [(part, _bounds(part.shape)) for part in parts if roles[part.group] == "stationary"]
    from .solid_connections import verify_connections
    rolling = {p["id"]:p["rolling_between"][0] for p in report["components"] if "rolling_between" in p}
    rolling_checks = 0
    exact_checks = 0
    tightest = None
    tolerance = 1e-5  # millimetres
    for moving, bounds in rotor:
        for fixed, fixed_bounds in stator:
            if any(a[1]+tolerance < b[0] or b[1]+tolerance < a[0] for a, b in zip(bounds, fixed_bounds)):
                continue
            if rolling.get(fixed.group) == moving.group:
                rolling_checks += 1
                continue
            clearance = moving.shape.distance(fixed.shape)
            exact_checks += 1
            if not math.isfinite(clearance) or clearance <= tolerance:
                raise ValueError(f"转静实体间隙不足：{moving.name} / {fixed.name}。")
            if tightest is None or clearance < tightest[0]:
                tightest = (clearance, moving.name, fixed.name)
    from .load_path import catalog_routes
    joints = verify_connections(parts, report["components"])
    joints["load_paths"] = catalog_routes(parts, report, joints)
    return {"stationary_solids": len(stator), "rotating_solids": len(rotor), "bounds_rejected_pairs": len(stator)*len(rotor)-exact_checks-rolling_checks,
            "intentional_roller_pairs": rolling_checks, "connections":joints,
            "exact_brep_pairs_checked": exact_checks, "minimum_exact_clearance_mm": tightest[0] if tightest else None,
            "minimum_exact_clearance_pair": list(tightest[1:]) if tightest else None,
            "scope": "Rotating versus stationary parts, using separating bounds and exact B-rep distances."}


def export_rotating_machine(recipe, output_dir):
    """Build once, validate the running clearance, and export the assembly and separate solids."""
    spec, report = compile_rotating_machine(recipe)
    files = export_cad(spec, output_dir, part_steps=True,
                       parts_validator=lambda parts: _check_running_clearance(parts, report))
    geometry = json.loads(Path(files["report"]).read_text(encoding="utf-8"))["assembly_geometry"]
    report["geometry_verification"] = geometry
    report["load_paths"] = geometry["connections"]["load_paths"]
    content = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
    signature = hashlib.sha256(content).hexdigest()[:16]
    target = Path(files["step"]).with_name(f"machine-report-{signature}.json")
    tmp = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(content)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    files["machine_report"] = str(target)
    return {"spec": spec, "report": report, "files": files}
