"""Stationary flow-path and bearing frames for the annotated rotor stack."""
import math

from .cad import ARRAY_OPERATIONS, airfoil_section_coordinates, validate_cad
from .rotating_machines import _Layout, _jacket
from .shaft_support import _frame


CASE_COLOR = [.42, .53, .60, .38]
VANE_COLOR = [.52, .60, .65, 1]


def _axial_envelope(row, recipe):
    """Allow for twisted, swept profiles when choosing the stator plane."""
    parameters = recipe["parameters"]
    axial = []
    for i in range(17):
        upper, lower = airfoil_section_coordinates(parameters, i / 16)
        axial.extend(point[2] for point in upper + lower)
    center = row["station_mm"]
    width = row["half_width_mm"]
    blend = .015 * max(parameters["root_chord"], parameters["tip_chord"])
    return center + min(-width, min(axial) - blend), center + max(width, max(axial) + blend)


def _guide_rows(layout, stations, rotor_parts, bore):
    recipes = {part["name"]: part for part in rotor_parts}
    bounds = [_axial_envelope(row, recipes[row["components"][1]]) for row in stations]
    result = []
    for i, (before, after) in enumerate(zip(stations, stations[1:])):
        start, stop = bounds[i][1], bounds[i + 1][0]
        gap = stop - start
        if gap <= .12:
            raise ValueError(f"第 {i+1} 与 {i+2} 道轮排之间没有足够的静叶轴向余隙。")
        z = (start + stop) / 2
        edge = max(before["root_radius_mm"], after["root_radius_mm"]) + .022 * bore
        chord = min(.60 * gap, .18 * (bore - edge))
        count = max(10, min(24, before["blade_count"] // 2))
        name = f"stack_stator_{i+1:02d}_vanes"
        seat_stock = max(.5, .06 * chord)
        parameters = {
            "root_radius": edge, "tip_radius": bore + seat_stock,
            "root_chord": chord, "tip_chord": .85 * chord,
            "thickness_ratio": .11, "camber_ratio": -.055,
            "stagger_root_deg": -27, "stagger_tip_deg": -17,
            "sweep": .04 * chord, "lean": 0, "count": count,
        }
        layout.add(name, f"第 {i+1} 道级间静叶", "airfoil_blade_row", parameters,
                   z, VANE_COLOR, rotation=(0, 0, 180 / count),
                   cuts=[_jacket(bore, bore + chord + 2 * seat_stock, 4 * chord, -2 * chord)])
        layout.components[-1]["module"] = "级间静叶"
        result.append({"group": name, "casing": "stack_casing", "station_mm": z,
                       "blade_count": count, "between_rows": [before["row"], after["row"]]})
    return result


def add_stack_support(spec, machine):
    """Augment the rotor recipe while retaining its original wheels and seats."""
    layout = _Layout(machine["dimensions_mm"])
    stations = machine["stations"]
    bore = max(row["tip_radius_mm"] for row in stations) + .055 * layout.radius
    width = .39 * machine["dimensions_mm"]["shaft_diameter"]
    front, rear = -width, layout.length + width
    ground = 1.31 * bore
    start, stop = front + .68 * width, rear - .68 * width

    parts = list(spec["parts"])
    shaft = parts[0]
    if shaft["name"] != "main_shaft" or shaft["operation"] != "cylinder":
        raise ValueError("多排转子缺少可延伸的贯通主轴。")
    # The existing end retainers remain at their original positions. The new
    # journals project beyond them so each inner race seats directly on the shaft.
    extension = 1.86 * width
    parts[0] = {**shaft, "position": [0, 0, -extension],
                "parameters": {**shaft["parameters"], "height": layout.length + 2 * extension}}
    layout.tube("stack_casing", "连续承力机匣", 1.09 * bore, bore, start, stop - start, CASE_COLOR)
    layout.components[-1]["module"] = "承力机匣"
    guides = _guide_rows(layout, stations, parts, bore)

    routes = []
    for side, label, z in (("front", "前", front), ("rear", "后", rear)):
        old_components = len(layout.components)
        station = {"station_mm": z, "diameter_mm": 2 * layout.shaft, "components": ["main_shaft"]}
        routes.append(_frame(layout, side, label, station, width, bore, ground))
        for component in layout.components[old_components:]:
            component["module"] = label + "支承与安装"
    for component in machine["components"]:
        component["module"] = "转子轮排与主轴"

    # Validate each independent construction batch before passing the combined
    # recipe to the existing section-aware exporter.
    assemblies = [
        validate_cad({**spec, "name": "Stack_rotor", "parts": parts}),
        validate_cad({**spec, "name": "Stack_stationary", "parts": layout.parts}),
    ]
    machine["components"].extend(layout.components)
    machine["family_label"] = "燃气轮机转静子总成"
    machine["stationary_rows"] = guides
    machine["load_paths"] = routes
    machine["clearance_mm"] = {**layout.clearance, "nominal_max_tip_to_casing": bore - max(
        row["tip_radius_mm"] for row in stations)}
    machine["casing_bore_radius_mm"] = bore
    machine["mount_plane_y_mm"] = -ground
    machine["counts"] = {**machine["counts"], "stator_rows": len(guides), "bearings": 2}
    assumptions = list(machine["assumptions"])
    assumptions[2:3] = [
        "轮排沿用转子输入，新增机匣内壁静叶、轴端滚动轴承、承力支板和安装座为概念补形。",
        "轴承布置在伸出的主轴端部。名义实体接触用于核对载荷传递路线，承力结构刚度和制造条件待校核。",
    ]
    machine["assumptions"] = assumptions
    machine["observations"].append("轮排组成和相对位置源自转子流程，静子、机匣和前后支承按装配空间补形。")
    combined = {**spec, "parts": [part for batch in assemblies for part in batch["parts"]],
                "assumptions": machine["assumptions"]}
    details = {component["id"]: {"title": component["label"], "module": component["module"]}
               for component in machine["components"]}
    return combined, assemblies, details


def needs_sections(parts):
    """Keep the normal exporter for assemblies within its single-spec budget."""
    from .cad import MAX_PARTS, MAX_SOLIDS

    return len(parts) > MAX_PARTS or sum(
        part["parameters"]["count"] if part["operation"] in ARRAY_OPERATIONS else 1
        for part in parts
    ) > MAX_SOLIDS


def check_stack_support(parts, machine):
    from collections import defaultdict
    from .load_path import audit_routes

    by_group = defaultdict(list)
    for part in parts:
        by_group[part.group].append(part)
    routes = audit_routes(parts, machine["load_paths"])
    if len(routes) != 2 or any(not route["connected"] for route in routes):
        raise ValueError(f"多排转子支承存在断开的承力接口：{routes}")
    shell_links = audit_routes(parts, [
        {"groups": ["front_bearing_casing", "stack_casing", "rear_bearing_casing"]}
    ])[0]["links"]
    if len(shell_links) != 2 or any(not link["connected"] for link in shell_links):
        raise ValueError("连续机匣未与前后承力机匣建立端面接触。")

    casing = by_group["stack_casing"][0].shape
    bore = machine["casing_bore_radius_mm"]
    rows = machine["stations"]
    rotor_bounds = []
    running_gaps = []
    for row in rows:
        disc, blades = (by_group[group][0].shape for group in row["components"])
        boxes = [disc.BoundingBox(), blades.BoundingBox()]
        rotor_bounds.append((min(box.zmin for box in boxes), max(box.zmax for box in boxes)))
        running_gaps.append(blades.distance(casing))
    if min(running_gaps) <= 1e-4:
        raise ValueError("动叶与承力机匣接触，径向运行余隙不足。")

    guide_checks = []
    for i, guide in enumerate(machine["stationary_rows"]):
        vanes = by_group[guide["group"]]
        if len(vanes) != guide["blade_count"]:
            raise ValueError(f"{guide['group']} 静叶实体数与配方不符。")
        # All members are rotations of this same solid around the casing axis.
        vane = vanes[0].shape
        box = vane.BoundingBox()
        axial_gap = min(box.zmin - rotor_bounds[i][1], rotor_bounds[i + 1][0] - box.zmax)
        area = sum(face.Area() for face in vane.Faces()
                   if face.geomType() == "CYLINDER"
                   and math.isclose(face._geomAdaptor().Cylinder().Radius(), bore, rel_tol=0, abs_tol=1e-5))
        if axial_gap <= 1e-4 or area <= 1e-8 or vane.distance(casing) > 1e-5:
            raise ValueError(f"{guide['group']} 缺少机匣内壁座面或与动轮轴向重叠。")
        guide_checks.append({"group": guide["group"], "seat_area_mm2": area, "minimum_axial_gap_mm": axial_gap})
    return {"load_paths": routes, "casing_interfaces": shell_links, "stationary_rows": guide_checks,
            "minimum_rotor_casing_gap_mm": min(running_gaps)}
