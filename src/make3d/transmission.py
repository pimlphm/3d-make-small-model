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


def _rotor(layout):
    layout.drive_shaft()
    width = min(.07 * layout.length, .18 * layout.radius)
    for name, station in (("front", .10), ("rear", .90)):
        layout.bearing(name, station * layout.length - width / 2, width, span_fraction=.11)


def _turned(layout, name, label, profile, color, **kwargs):
    layout.add(name, label, "revolve", {"profile": profile, "angle": 360},
               layout.length / 2, color, rotating=True, **kwargs)


def _hub(layout, name, width):
    """Leave a full cylindrical land for the web or the spoke roots."""
    outer = max(.255 * layout.radius, layout.shaft + .10 * layout.radius)
    half = min(.29 * layout.length, max(.16 * layout.radius, .48 * width))
    bevel = min(.06 * half, .02 * layout.radius)
    side = [[layout.shaft, -half], [outer - bevel, -half], [outer, -half + bevel]]
    _turned(layout, name, "轮毂", side + [[r, -z] for r, z in reversed(side)], _STEEL)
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
    layout.tube("pulley_web", "带轮减重孔腹板", inner, hub, (length - web) / 2, web,
                _CAST, rotating=True, cuts=holes)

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
    return ["带轮按轮毂、带六个减重孔的腹板和多槽轮缘分体表达，随轴同速转动。",
            f"轮缘有 {n} 道 V 槽，槽角暂取 40°，槽距和槽深随轮宽估算，带型及配合尺寸待核定。",
            "两端支承为概念布置，模型未计算皮带张力、滑移及横向带载荷。"]


def _spoke(inner, outer, n):
    """Tapered curved arm with circular seating arcs on the hub and rim."""
    root_width = min(.085 * outer, .58 * inner * math.sin(math.pi / n))
    sweep = min(.25, .57 * math.pi / n)

    def at(fraction, side):
        radius = inner + fraction * (outer - inner)
        width = root_width * (1 - .36 * fraction)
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
            "轮辐厚度、弯曲方向、轮缘剖面及支承均按概念比例设置，动力学采用等效刚盘惯量。",
            "模型未计算离心应力、局部疲劳、储能限值或安全转速。"]


def pin_coupling(layout, counts):
    """Two flanges with pin bores, sleeves, headed pins and retaining nuts."""
    _rotor(layout)
    n = counts.get("pins") or 6
    r, length = layout.radius, layout.length
    orbit = .72 * r
    sleeve = min(.135 * r, .68 * orbit * math.sin(math.pi / n))
    pin = .54 * sleeve
    span = min(.28 * length, .78 * r)
    inner, outer = .075 * span, .476 * span
    bevel = .04 * span
    mid = length / 2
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

    cap = min(.18 * span, 1.05 * pin)
    row = {"count": n, "orbit_radius": orbit}
    layout.add("coupling_pin", "联轴柱销", "cylinder_row",
               {**row, "radius": pin, "height": 2 * outer + 1.2 * cap},
               mid - outer, _STEEL, rotating=True)
    layout.add("coupling_bush", "弹性套", "cylinder_row",
               {**row, "radius": sleeve, "height": outer - inner}, mid + inner,
               _ELASTOMER, rotating=True, cuts=[_bore(pin, outer - inner, orbit, 0)])
    layout.add("coupling_pin_head", "柱销头", "cylinder_row",
               {**row, "radius": 1.72 * pin, "height": cap},
               mid - outer - cap, _STEEL, rotating=True)
    hexagon = [_polar(1.82 * pin, i * math.tau / 6) for i in range(6)]
    for i, (x, y) in enumerate(positions):
        layout.add(f"coupling_nut_{i+1:02d}", f"锁紧螺母 {i+1}", "extrude",
                   {"polygon": hexagon, "height": cap}, mid + outer, _BRONZE, x=x, y=y,
                   rotating=True, rotation=(0, 0, i * 360 / n), cuts=[_bore(pin, cap, 0, 0)])

    return [f"两半联轴器分体建模，{n} 根柱销穿过主动侧孔和从动侧弹性套，法兰端面之间留有轴向间隙。",
            "两根对接轴简化为一根连续等效主轴，支承、柱销及弹性套尺寸为概念值，省略螺纹及安装公差。",
            "动力学按同速刚性连接和统一等效密度计算，未求解弹性套变形、扭振、偏心补偿及传扭能力。"]

