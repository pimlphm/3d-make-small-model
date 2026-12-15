"""Coaxial drive components. Radial profiles use (radius, axial position) in mm."""

import math


_STEEL = [.57, .63, .68, 1]
_CAST = [.30, .42, .51, 1]
_RIM = [.46, .53, .58, 1]
_BRONZE = [.80, .56, .27, 1]
_ELASTOMER = [.15, .20, .22, 1]


def _polar(radius, angle):
    return [radius * math.cos(angle), radius * math.sin(angle)]


def _bore(radius, height, x, y):
    # Run the cutter past both faces, in the untransformed part frame.
    return {"operation": "cylinder", "parameters": {"radius": radius, "height": height * 1.2},
            "position": [x, y, -.1 * height], "rotation": [0, 0, 0]}


def _rotor(layout, gap=0):
    if gap:
        height = (layout.length - gap) / 2
        for name, label, z in (("main_shaft", "主动轴", 0), ("driven_shaft", "从动轴", height + gap)):
            layout.add(name, label, "cylinder", {"radius": layout.shaft, "height": height},
                       z, _STEEL, rotating=True)
        layout.clearance["coupling_shaft_gap_axial"] = gap
    else:
        layout.drive_shaft()
    width = min(.07 * layout.length, .18 * layout.radius)
    # The housing surrounds the outer race; the feet share a bed below the
    # swept rim. Use matching solid fasteners and bores in both interfaces.
    r, mid = layout.radius, layout.length / 2
    foot = min(.16 * layout.length, .39 * r)
    bolt = min(.12 * foot, .045 * r)
    plate_cuts = []
    for name, station, label in (("front", .10, "前"), ("rear", .90, "后")):
        z = station * layout.length
        seat = layout.bearing(name, z - width / 2, width, span_fraction=.11)
        top = seat + .075 * r
        outline = [[top, 0], [.52 * r, -.91 * r], [.79 * r, -.91 * r],
                   [.79 * r, -1.05 * r], [-.79 * r, -1.05 * r], [-.79 * r, -.91 * r],
                   [-.52 * r, -.91 * r], [-top, 0]]
        profile = [{"kind": "line", "start": a, "end": b} for a, b in zip(outline, outline[1:])]
        profile.append({"kind": "arc", "start": outline[-1], "mid": [0, top], "end": outline[0]})
        feet_cuts = []
        for side, x in (("left", -.65 * r), ("right", .65 * r)):
            for target, y0, z0 in ((plate_cuts, -1.10 * r, z - mid), (feet_cuts, 0, foot / 2)):
                target.append({"operation": "cylinder", "parameters": {"radius": bolt, "height": .30 * r},
                               "position": [x, -1.18 * r - y0, z0], "rotation": [-90, 0, 0]})
            shank = .24 * r
            head = [[0, 0], [bolt, 0], [bolt, shank], [1.6 * bolt, shank],
                    [1.6 * bolt, shank + .8 * bolt], [0, shank + .8 * bolt]]
            layout.add(f"{name}_{side}_foot_bolt", label + "座固定螺栓", "revolve",
                       {"profile": head, "angle": 360}, z, _STEEL, x=x, y=-1.15 * r,
                       rotation=(-90, 0, 0))
        hole = {"kind": "circle", "center": [0, 0], "radius": seat}
        layout.add(f"{name}_pedestal", label + "轴承座", "profile_extrude",
                   {"outer": profile, "holes": [[hole]], "height": foot},
                   z - foot / 2, _CAST, cuts=feet_cuts)
    layout.add("support_bed", "公共底座", "box", {"size": [1.72 * r, .10 * r, .96 * layout.length]},
               mid, _RIM, y=-1.10 * r, cuts=plate_cuts)
    layout.clearance["rim_to_bed_radial"] = .05 * r


def keyed_beam(parts, family):
    """Construct a beam-only copy, keeping the CAD shafts and their keyways intact."""
    by_name = {p["name"]: p for p in parts}
    names = ["main_shaft", "driven_shaft"] if family == "pin_coupling" else ["main_shaft"]
    if not all(name in by_name for name in names):
        return None
    main, last = by_name[names[0]], by_name[names[-1]]
    for name in names:
        part = by_name[name]
        cuts = part.get("cuts", [])
        if (part["operation"] != "cylinder" or part["parameters"]["radius"] != main["parameters"]["radius"]
                or any(part["rotation"]) or any(part["position"][:2])
                or len(cuts) != 1 or cuts[0]["operation"] != "box"):
            return None
    if len(names) > 1 and last["position"][2] <= main["position"][2] + main["parameters"]["height"]:
        raise ValueError("联轴器对接轴之间缺少轴向间隙。")
    height = last["position"][2] + last["parameters"]["height"] - main["position"][2]
    return {**main, "cuts": [], "beam_members": names,
            "parameters": {**main["parameters"], "height": height}}


def _turned(layout, name, label, profile, color, **kwargs):
    layout.add(name, label, "revolve", {"profile": profile, "angle": 360},
               layout.length / 2, color, rotating=True, **kwargs)


def _key(layout, shaft_name, hub_name, center, length, through_length):
    """A fitted parallel key. Side faces transfer load, with relief over the crown."""
    shaft, hub = (next(p for p in layout.parts if p["name"] == name) for name in (shaft_name, hub_name))
    s = layout.shaft
    width, bottom, crown = .47 * s, .81 * s, 1.15 * s
    relief = min(.015 * s, .003 * layout.radius)
    # Keep the slot bottom in the cylindrical shaft and the bore keyway open.
    for item, low, high, extent in ((shaft, bottom, 1.08 * s, length),
                                    (hub, .9 * s, crown + relief, through_length)):
        item.setdefault("cuts", []).append({
            "operation": "box", "parameters": {"size": [width, high - low, extent]},
            "position": [0, (low + high) / 2, center - item["position"][2]],
            "rotation": [0, 0, 0]})
    layout.add(hub_name + "_key", "传动平键", "box", {"size": [width, crown - bottom, length]},
               center, _BRONZE, y=(bottom + crown) / 2, rotating=True)
    layout.clearance[hub_name + "_key_top"] = relief


def _hub(layout, name, width):
    """Leave a full cylindrical land for the web or the spoke roots."""
    outer = max(.255 * layout.radius, layout.shaft + .10 * layout.radius)
    half = min(.29 * layout.length, max(.16 * layout.radius, .48 * width))
    bevel = min(.06 * half, .02 * layout.radius)
    side = [[layout.shaft, -half], [outer - bevel, -half], [outer, -half + bevel]]
    _turned(layout, name, "轮毂", side + [[r, -z] for r, z in reversed(side)], _STEEL)
    _key(layout, "main_shaft", name, layout.length / 2, 1.64 * half, 2.2 * half)
    # Axial location against the two hub faces; do not cover the shaft bearings.
    collar = min(.04 * layout.length, .07 * layout.radius)
    for end, z in (("front", -half - collar), ("rear", half)):
        layout.tube(name + "_" + end + "_collar", "轴向定位环", .5 * (outer + layout.shaft),
                    layout.shaft, layout.length / 2 + z, collar, _STEEL, rotating=True)
    return outer


def v_belt_pulley(layout, counts):
    """A grooved pulley with real V flanks, root flats and a perforated web."""
    _rotor(layout)
    n = counts.get("belt_grooves") or 3
    r, length = layout.radius, layout.length
    width = min(.46 * length, (n + .45) * .17 * r)
    pitch = width / (n + .45)
    hub = _hub(layout, "pulley_hub", width)
    inner = .71 * r
    web = min(.40 * width, .092 * r)
    orbit = (hub + inner) / 2
    holes = [_bore(.28 * (inner - hub), web, *_polar(orbit, i * math.tau / 6)) for i in range(6)]
    # Thickened root and rim seats taper toward the lightened web.
    web_side = [[hub, -.8 * web], [hub + .12 * (inner - hub), -.5 * web],
                [inner - .12 * (inner - hub), -.5 * web], [inner, -.8 * web]]
    for cut in holes:
        cut["position"][2] = -.6 * web
    _turned(layout, "pulley_web", "带轮减重孔腹板",
            web_side + [[x, -z] for x, z in reversed(web_side)], _CAST, cuts=holes)

    # A constant 40-degree included angle and six radial lightening holes are
    # sketch defaults only. No belt section or tension is inferred.
    lip = .075 * pitch
    half = width / 2
    floor = r - .30 * pitch / math.tan(math.radians(20))
    section = [[inner, -half], [r - lip, -half], [r, -half + lip]]
    for i in range(n):
        center = (i - (n - 1) / 2) * pitch
        section.extend([[r, center - .40 * pitch], [floor, center - .10 * pitch],
                        [floor, center + .10 * pitch], [r, center + .40 * pitch]])
    section.extend([[r, half - lip], [r - lip, half], [inner, half]])
    _turned(layout, "pulley_grooved_rim", "V 槽轮缘", section, _RIM)
    return ["带轮按平键传扭、双环轴向定位。带六孔的腹板两端加厚，沿圆柱面与轮毂及轮缘一体连接。",
            f"轮缘有 {n} 道 V 槽，槽角暂取 40°，槽距和槽深随轮宽估算，带型及配合尺寸待核定。",
            "两端支承为概念布置，模型未计算皮带张力、滑移及横向带载荷。"]


def _spoke(inner, outer, n):
    """Tapered curved arm with circular seating arcs on the hub and rim."""
    root_width = min(.085 * outer, .58 * inner * math.sin(math.pi / n))
    sweep = min(.25, .57 * math.pi / n)

    def at(fraction, side):
        radius = inner + fraction * (outer - inner)
        # Flared seats at the roots and tips distribute load into both rings.
        width = root_width * (1.23 - 1.67 * fraction + 1.29 * fraction ** 2)
        angle = sweep * fraction ** 2 + side * math.asin(width / radius)
        return _polar(radius, angle)

    a, b, c, d = at(0, -1), at(1, -1), at(1, 1), at(0, 1)
    return [{"kind": "arc", "start": start, "mid": middle, "end": end} for start, middle, end in
            [(a, at(.5, -1), b), (b, at(1, 0), c), (c, at(.5, 1), d), (d, at(0, 0), a)]]


def flywheel(layout, counts):
    """Thick machined rim joined to the shaft hub by individually named arms."""
    _rotor(layout)
    n = counts.get("spokes") or 6
    r, length = layout.radius, layout.length
    width = min(.40 * length, .34 * r)
    inner = .78 * r
    hub = _hub(layout, "flywheel_hub", width)
    half, bevel = width / 2, .065 * width
    side = [[inner, -half + bevel], [inner + bevel, -half], [r - bevel, -half], [r, -half + bevel]]
    _turned(layout, "flywheel_rim", "储能轮缘", side + [[rad, -z] for rad, z in reversed(side)], _RIM)
    thickness = min(.53 * width, .14 * r)
    profile = _spoke(hub, inner, n)
    for i in range(n):
        layout.add(f"flywheel_spoke_{i+1:02d}", f"弧形轮辐 {i+1}", "profile_extrude",
                   {"outer": profile, "holes": [], "height": thickness}, (length - thickness) / 2,
                   _CAST, rotating=True, rotation=(0, 0, 360 * i / n))
    return [f"飞轮含厚轮缘、轮毂和 {n} 根渐缩弧形轮辐，辐条两端与轮缘及轮毂按圆弧贴合。",
            "平键传扭，双环轴向定位。轮辐与两端环面按一体铸造表达，厚度和轮缘剖面待核，动力学采用等效刚盘惯量。",
            "模型未计算离心应力、局部疲劳、储能限值或安全转速。"]


def pin_coupling(layout, counts):
    """Two flanges with pin bores, sleeves, headed pins and retaining nuts."""
    n = counts.get("pins") or 6
    r, length = layout.radius, layout.length
    orbit = .72 * r
    sleeve = min(.135 * r, .68 * orbit * math.sin(math.pi / n))
    pin = .54 * sleeve
    span = min(.28 * length, .78 * r)
    inner, outer = .075 * span, .476 * span
    bevel = .04 * span
    mid = length / 2
    _rotor(layout, gap=.24 * span)
    positions = [_polar(orbit, math.tau * i / n) for i in range(n)]
    layout.clearance["coupling_flange_gap_axial"] = 2 * inner

    # Mirrored hub shoulders with unequal bore diameters. The driven flange
    # receives a sleeve, the driving flange the bare cylindrical part of the pin.
    for sign, name, label, hole in [(-1, "driving_hub", "主动半联轴器", pin),
                                     (1, "driven_hub", "从动半联轴器", sleeve)]:
        side = [[layout.shaft, inner], [r - bevel, inner], [r, inner + bevel],
                [r, outer - bevel], [r - bevel, outer], [.47 * r, outer],
                [.39 * r, outer + .13 * span], [.39 * r, span - bevel],
                [.39 * r - bevel, span], [layout.shaft, span]]
        cuts = [{"operation": "cylinder", "parameters": {"radius": hole, "height": span * 1.2},
                 "position": [x, y, -.60 * span], "rotation": [0, 0, 0]} for x, y in positions]
        _turned(layout, name, label, [[radius, z * sign] for radius, z in side],
                _CAST if sign < 0 else _RIM, cuts=cuts)
        _key(layout, "main_shaft" if sign < 0 else "driven_shaft", name,
             mid + sign * .56 * span, .70 * span, 1.10 * span)

    cap = min(.18 * span, 1.05 * pin)
    row = {"count": n, "orbit_radius": orbit}
    # A proud bush and an annular retainer keep the nut off the driven
    # flange. The pin and its head are turned as one solid.
    proud, washer = .14 * cap, .23 * cap
    layout.clearance["coupling_retainer_standoff"] = proud
    height = outer - inner + proud
    layout.add("coupling_bush", "弹性套", "cylinder_row",
               {**row, "radius": sleeve, "height": height}, mid + inner,
               _ELASTOMER, rotating=True, cuts=[_bore(pin, height, orbit, 0)])
    layout.add("coupling_washer", "柱销压垫", "cylinder_row",
               {**row, "radius": .99 * sleeve, "height": washer}, mid + outer + proud,
               _STEEL, rotating=True, cuts=[_bore(1.045 * pin, washer, orbit, 0)])
    nut_start = outer + proud + washer
    tip = nut_start + 1.22 * cap
    head = 1.72 * pin
    chamfer = .16 * cap
    section = [[0, -outer - cap], [head - chamfer, -outer - cap], [head, -outer - cap + chamfer],
               [head, -outer], [pin, -outer], [pin, tip - chamfer], [pin - chamfer, tip], [0, tip]]
    hexagon = [_polar(1.82 * pin, i * math.tau / 6) for i in range(6)]
    for i, (x, y) in enumerate(positions):
        _turned(layout, f"coupling_pin_{i:03d}", f"带头联轴柱销 {i+1}", section, _STEEL, x=x, y=y)
        layout.add(f"coupling_nut_{i+1:02d}", f"锁紧螺母 {i+1}", "extrude",
                   {"polygon": hexagon, "height": cap}, mid + nut_start, _BRONZE, x=x, y=y,
                   rotating=True, rotation=(0, 0, i * 360 / n), cuts=[_bore(pin, cap, 0, 0)])

    return [f"两半联轴器分体建模，{n} 根柱销穿过主动侧孔和从动侧弹性套，法兰端面之间留有轴向间隙。",
            "两根独立轴分别由平键传扭，销头与销杆一体，压垫压在凸出法兰的弹性套上，省略螺纹。",
            "动力学采用连续等效主轴和统一材料，未求解弹性套变形、扭振、偏心补偿及传扭能力。"]

