"""Inferred radial bearing frames for a measured, two-ended shaft, in mm.

All new solids are outside the measured turning. No part of the inferred
frame contributes to the shaft inertia except the two rotating inner races.
"""
from __future__ import annotations

import math

import numpy as np

from .cad import MAX_DIMENSION, validate_cad
from .rotating_machines import _Layout, _cylinder_cut, _seated_strut


def _barrel(stations, start, stop, end_bore, clearance):
    """Upper convex envelope of both ends of each land, in (z, r) order.

    This spans recesses between disks rather than filling the recesses with
    casing. Keep both end faces cylindrical where they meet the end frames.
    """
    corners = {}
    for station in stations[1:-1]:
        radius = station["diameter_mm"]/2 + clearance
        for z in (station["start_mm"], station["end_mm"]):
            corners[z] = max(corners.get(z, 0), radius)
            # Avoid a near-radial wall next to a disk by enlarging the end frame.
            end_bore = max(end_bore, radius - min(z-start, stop-z))
    hull = []
    for z, r in [(start, end_bore), *sorted(corners.items()), (stop, end_bore)]:
        while len(hull) >= 2:
            (a, ra), (b, rb) = hull[-2:]
            if (r-rb)*(b-a) < (rb-ra)*(z-b) - 1e-8:
                break
            hull.pop()
        hull.append((z, r))
    if len(hull) > 64:  # the CAD profile holds at most 128 points
        end_bore = max(r for _, r in hull)
        return [(start, end_bore), (stop, end_bore)]
    return hull


def _mount(layout, name, label, radius, z, width, ground):
    """Saddle cut to the frame OD, with two through holes normal to the bed."""
    foot = ground - .13*radius
    right = [[.94*radius, -ground], [.94*radius, -foot],
             [.56*radius, -foot], [.45*radius, -.76*radius]]
    polygon = right + [[-x, y] for x, y in reversed(right)]
    cuts = [_cylinder_cut(radius, 1.4*width, (0, 0, -.2*width))]
    for sign in (-1, 1):
        cuts.append(_cylinder_cut(min(.061*radius, .14*width), .25*radius,
                                  (sign*.75*radius, -ground-.05*radius, width/2), (-90, 0, 0)))
    layout.add(name, label, "extrude", {"height": width, "polygon": polygon},
               z-width/2, [.27, .38, .45, 1], cuts=cuts)


def _frame(layout, key, label, station, width, bore, ground):
    """A radial bearing, four solid struts, stationary ring and drilled mount."""
    z, d = station["station_mm"], station["diameter_mm"]
    # These dimensions refer to the actual end journal, not the minimum
    # diameter of the shaft. An end shoulder remains in the contact chain.
    orbit, roller = .71*d, .10*d
    race, seat, rim = .92*d, 1.06*d, .91*bore
    inner, outer = key+"_bearing_inner_race", key+"_bearing_outer_race"
    rollers, housing = key+"_bearing_rollers", key+"_bearing_housing"
    collar, casing, mount = key+"_stator_ring", key+"_bearing_casing", key+"_mount"
    layout.tube(inner, label+"轴承内圈", orbit-roller, d/2, z-width/2, width,
                [.62, .67, .72, 1], rotating=True)
    layout.add(rollers, label+"圆柱滚子", "cylinder_row",
               {"radius": roller, "orbit_radius": orbit, "height": .78*width, "count": 12},
               z-.39*width, [.79, .68, .43, 1])
    layout.components[-1]["rolling_between"] = [inner, outer]
    layout.tube(outer, label+"轴承外圈", race, orbit+roller, z-width/2, width,
                [.62, .67, .72, 1])
    layout.tube(housing, label+"轴承座", seat, race, z-.57*width, 1.14*width,
                [.31, .44, .51, 1])
    for i in range(4):
        _seated_strut(layout, f"{key}_support_strut_{i+1}", label+"径向承力支板",
                      seat, rim, .24*d, (i-1)*math.pi/2, z-.43*width, .86*width)
    layout.tube(collar, label+"静子支承环", bore, rim, z-.57*width, 1.14*width,
                [.37, .51, .57, 1])
    layout.tube(casing, label+"承力机匣", 1.09*bore, bore, z-.68*width, 1.36*width,
                [.44, .55, .63, 1])
    _mount(layout, mount, label+"鞍形安装座", 1.09*bore, z, 1.22*width, ground)
    layout.clearance[key+"_bearing_race_gap"] = 2*roller
    return {"label": label+"支承", "station_mm": z, "shaft": "main_shaft",
            "groups": [*station["components"], inner, rollers, outer, housing,
                       key+"_support_strut_1", collar, casing, mount]}


def add_stationary_frame(spec, machine):
    """Augment a fresh shaft report and return its assembly specification."""
    stations = machine["stations"]
    first, last = stations[0], stations[-1]
    dims = machine["dimensions_mm"]
    layout = _Layout(dims)
    widths = [min(.53*s["diameter_mm"], .51*(s["end_mm"]-s["start_mm"])) for s in (first, last)]
    # Avoid inventing a bearing on a hairline step or outside the CAD budget.
    def shaft_only():
        note = "轴端可用等径段或建模尺寸范围不足以布置两套支承，仅保留原始轴形。轴承站位待核。"
        machine["assumptions"].append(note)
        return {**spec, "assumptions": list(machine["assumptions"])}

    if any(w < max(.35, .18*s["diameter_mm"]) for s, w in zip((first, last), widths)):
        return shaft_only()
    front, rear = widths
    clearance = .055*layout.radius
    contour = _barrel(stations, first["station_mm"]+.68*front, last["station_mm"]-.68*rear,
                      max(.62*layout.radius, 1.55*first["diameter_mm"], 1.55*last["diameter_mm"]),
                      clearance)
    bore = contour[0][1]
    wall = .055*bore
    ground = max(1.09*bore, max(r for _, r in contour)+wall) + .25*bore
    if ground > MAX_DIMENSION:
        return shaft_only()
    # A concave piecewise-linear bore attains the minimum over a land at
    # one of its ends. Beyond the barrel the end frames use this same bore.
    zs, radii = zip(*contour)
    ends = [[s["start_mm"], s["end_mm"]] for s in stations]
    outer = np.array([s["diameter_mm"]/2 for s in stations])
    minimum = float(np.min(np.interp(ends, zs, radii).min(axis=1)-outer))
    if minimum < clearance-1e-7:
        raise ValueError("随形机匣与轴盘间的径向间隙不足。")
    profile = [[r, z] for z, r in contour] + [[r+wall, z] for z, r in reversed(contour)]
    layout.add("shaft_casing", "随形中段机匣", "revolve", {"angle": 360, "profile": profile},
               0, [.48, .61, .69, .38])
    layout.components[-1]["module"] = "承力机匣"
    layout.clearance["casing_to_turning_min_radial"] = minimum
    machine["load_paths"] = []
    for side, label, end, width in (("front", "前", first, front), ("rear", "后", last, rear)):
        marker = len(layout.components)
        machine["load_paths"].append(_frame(layout, side, label, end, width, bore, ground))
        for component in layout.components[marker:]:
            component["module"] = label+"支承与安装"
    for component in machine["components"]:
        component["module"] = "主轴与轮盘"
    machine["mount_plane_y_mm"] = -ground
    machine["components"].extend(layout.components)
    machine["clearance_mm"] = layout.clearance
    machine["assumptions"].extend([
        "前后支承按两端等径段中心补形。轴承、座、支板、静环、机匣及带孔安装座为推定结构，图中未量得。",
        "承力路径沿下支板示踪至两座共面底脚。滚子按名义线接触，未建保持架、止推与地脚螺栓。接触不代表强度或装配工艺已验证。",
    ])
    return validate_cad({**spec, "parts": spec["parts"]+layout.parts, "assumptions": machine["assumptions"]})
