"""Disclosed meridional-profile engine concepts with closed solid airfoil rows.

The sketch can constrain the external meridional contours and row locations.
Unseen blade sections, drums, guide vanes and liners are explicit procedural
assumptions. This module constructs B-rep geometry, not neural weight updates.
Normalized profile stations use total length and maximum external radius.
"""
from __future__ import annotations

import math
from typing import Any

from .cad import validate_cad


def _curve(points, subdivisions=4):
    """Sample a monotone piecewise Hermite interpolation without overshoot."""
    points = sorted(points)
    if len(points) < 2:
        raise ValueError("A meridional profile needs at least two distinct stations")
    x, y = zip(*points)
    h = [b - a for a, b in zip(x, x[1:])]
    if min(h) <= 0:
        raise ValueError("Meridional stations must have distinct axial positions")
    d = [(b - a) / width for a, b, width in zip(y, y[1:], h)]
    slopes = [d[0]]
    for i in range(1, len(points) - 1):
        if d[i - 1] * d[i] <= 0:
            slopes.append(0.)
        else:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            slopes.append((w1 + w2) / (w1 / d[i - 1] + w2 / d[i]))
    slopes.append(d[-1])
    result = []
    for i, width in enumerate(h):
        for j in range(subdivisions):
            t = j / subdivisions
            value = ((2 * t ** 3 - 3 * t ** 2 + 1) * y[i]
                     + (t ** 3 - 2 * t ** 2 + t) * width * slopes[i]
                     + (-2 * t ** 3 + 3 * t ** 2) * y[i + 1]
                     + (t ** 3 - t ** 2) * width * slopes[i + 1])
            result.append((x[i] + t * width, value))
    result.append(points[-1])
    return result


def _at(points, z):
    if z <= points[0][0]:
        return points[0][1]
    for (za, ra), (zb, rb) in zip(points, points[1:]):
        if z <= zb:
            return ra + (rb - ra) * (z - za) / (zb - za)
    return points[-1][1]


def _profile_interval(points, start, end):
    """Clip the sampled meridian and reuse its interpolation at shared seats."""
    epsilon = 1e-12 * max(1., abs(start), abs(end))
    return [(start, _at(points, start)),
            *((z, radius) for z, radius in points if start + epsilon < z < end - epsilon),
            (end, _at(points, end))]


def _profile_stations(profile, key, fallback):
    if not profile:
        return fallback
    stations = profile.get("stations", [])
    values = []
    for s in stations:
        if key not in s or s[key] is None:
            continue
        z, r = s["z"], s[key]
        if isinstance(z, bool) or isinstance(r, bool) or not isinstance(z, (float, int)) or not isinstance(r, (float, int)):
            raise ValueError("Profile stations must contain finite numeric z/r values")
        if not math.isfinite(z) or not math.isfinite(r) or not 0 <= z <= 1 or not .005 <= r <= 1:
            raise ValueError("Profile stations must be normalized to z in [0,1] and radius in [.005,1]")
        values.append((float(z), float(r)))
    if len(values) < 2:
        return fallback
    if len(values) > 16 or len({z for z, _ in values}) != len(values):
        raise ValueError("Profile must contain 2..16 distinct axial contour stations")
    return sorted(values)


def _turbofan_flow_rails(rear):
    """Return exterior and gas-path surfaces for a generic installed turbofan."""
    terminal = min(.34, max(.235, rear))
    # The leading-edge radius rounds inward. The fan runs aft of the throat.
    nacelle = [
        (0., .916, .914), (.010, .948, .881), (.035, .980, .854),
        (.095, 1., .864), (.195, .997, .887), (.30, .976, .878),
        (.43, .923, .840), (.53, .858, .798), (.61, .775, .765),
    ]
    # The external core passes through the bypass exit and narrows to a
    # separate core exhaust. These surfaces surround the internal stage cases.
    core_cowl = [
        (.164, .340, .335), (.19, .418, .384), (.25, .521, .479),
        (.38, .529, .470), (.52, .501, .445), (.67, .465, .425),
        (.78, .432, .395), (.86, .385, .348), (.91, .352, .320),
        (.96, min(.339, terminal + .03), min(.309, terminal + .008)),
        (1., terminal, terminal - .014),
    ]

    def rails(stations):
        exterior = _curve([(z, outer) for z, outer, _ in stations])
        interior = _curve([(z, inner) for z, _, inner in stations])
        return exterior, interior

    return rails(nacelle), rails(core_cowl)


def compile_engine_geometry(recipe: dict, profile: dict | None = None) -> dict:
    """Expand typed concept facts and optional measured contours into CAD data.

    ``profile.stations`` contains ``z``, ``outer_radius``, optional
    ``core_radius`` and ``hub_radius``. ``profile.blade_bands`` optionally gives
    ordered ``fan``, ``compressor`` and ``turbine`` axial center fractions.
    Missing data uses explicitly disclosed concept defaults. L, D and supplied
    stage/blade counts are retained; impossible contour/blade layouts fail.
    """
    length, radius = float(recipe["length_mm"]), float(recipe["diameter_mm"]) / 2
    if not math.isfinite(length + radius) or min(length, radius) <= 0:
        raise ValueError("Engine length and radius must be positive finite numbers")
    kind = recipe["model_kind"]
    if kind not in ("turbofan", "axial_compressor", "axial_turbine"):
        raise ValueError("Unsupported profiled engine category")
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("Sketch profile must be a data object")
    rear = float(recipe["rear_ratio"])
    # The installed fan and open exhaust require axial room at the supplied
    # scale. Keep the previous layout for extremely wide geometric concepts.
    separate_flow = kind == "turbofan" and profile is None and length >= 2.6 * radius
    if kind == "turbofan":
        outer_default = [(0, .79), (.074, 1), (.27, .975), (.52, .84), (.74, .65), (.92, .405), (1, rear)]
        core_default = [(.167, .165), (.25, .44), (.50, .40), (.58, .49), (.68, .44), (.84, .205), (.944, .14)]
    else:
        outer_default = [(0, 1), (.12, 1), (.85, max(.4, rear)), (1, rear)]
        core_default = [(.04, .86), (.3, .85), (.7, max(.3, rear * .85)), (.96, max(.25, rear * .8))]
    outer_anchors = _profile_stations(profile, "outer_radius", outer_default)
    # D is an observation. Normalizing a sampled contour establishes that scale.
    peak = max(r for _, r in outer_anchors)
    outer_anchors = [(z, r / peak) for z, r in outer_anchors]
    if outer_anchors[0][0] > 0 or outer_anchors[-1][0] < 1:
        raise ValueError("The outer sketch contour must cover the full length")
    outer = _curve(outer_anchors)
    core_anchors = _profile_stations(profile, "core_radius", core_default)
    if separate_flow:
        (nacelle_outer, nacelle_inner), (cowl_outer, cowl_inner) = _turbofan_flow_rails(rear)
        core_anchors = [(.167, .239), (.225, .385), (.39, .406), (.52, .370), (.625, .391),
                        (.74, .350), (.84, .283), (.905, .258), (.956, .220)]
    core = _curve(core_anchors)
    # The inner radial surface is a radial offset, a clearly disclosed wall rule.
    wall = min(radius * .018, length * .006)
    core_wall = wall * .72
    for z, r in core:
        casing_limit = _at(cowl_inner if separate_flow else outer, z)
        wall_allowance = .003 * radius if separate_flow else 2 * wall
        if r * radius + wall_allowance >= casing_limit * radius:
            raise ValueError("Sketch core contour does not fit inside the external casing")

    bands = profile.get("blade_bands", {}) if profile else {}
    def rows(label, count, start, end):
        supplied = bands.get(label)
        if supplied is not None:
            if not isinstance(supplied, list) or len(supplied) != count or any(isinstance(z, bool) or not isinstance(z, (int, float)) or not .02 <= z <= .97 or not math.isfinite(z) for z in supplied):
                raise ValueError(f"Measured {label} row centers must retain the supplied stage count")
            if any(a >= b for a, b in zip(supplied, supplied[1:])):
                raise ValueError("Measured blade rows must be strictly axially ordered")
            return list(supplied)
        return [start + (end - start) * i / (count - 1) if count > 1 else (start + end) / 2 for i in range(count)]
    comp = rows("compressor", recipe["compressor_stages"], recipe["compressor_start_fraction"], recipe["compressor_end_fraction"])
    turb = rows("turbine", recipe["turbine_stages"], recipe["turbine_start_fraction"], recipe["turbine_end_fraction"])
    fan_z = rows("fan", 1, .113, .113)[0] if kind == "turbofan" else None
    all_rows = comp + turb
    if not all_rows:
        raise ValueError("Engine requires at least one core rotor row")
    if comp and turb and comp[-1] >= turb[0] - .04:
        raise ValueError("Compressor and turbine rows need an ordered combustion gap")
    if any(not core[0][0] < z < core[-1][0] for z in all_rows):
        raise ValueError("Core rotor rows must lie within the supplied core contour")
    shaft = min(radius * float(recipe["shaft_ratio"]), radius * .11,
                min(_at(core, z) * radius for z in all_rows) * .22)
    # The hub follows the visible centerbody envelope when that contour is known.
    # Separate a compressor drum from the slender shaft through the combustor.
    # The previous fixed 0.175R hub produced very tall, needle-like core blades.
    # These are disclosed family proportions, overridden by observed hub data.
    hub_default=[]
    for group,lo,hi in ((comp,.64,.77),(turb,.72,.55)):
        for i,z in enumerate(group):
            ratio=lo+(hi-lo)*i/max(1,len(group)-1)
            hub_default.append((z,ratio*(_at(core,z)-core_wall/radius*2.1)))
    first_z,first_r=hub_default[0]
    last_z,last_r=hub_default[-1]
    hub_default += [(max(.02,min(first_z-.025,core[0][0]-.02)),first_r*.86),
                    (min(.965,last_z+.04),min(last_r*.7,(_at(core,min(.965,last_z+.04))-core_wall/radius*2.1)*.60))]
    if comp and turb:
        neck=max(shaft/radius*1.4,.055)
        hub_default += [(comp[-1]+.024,hub_default[len(comp)-1][1]*.85),
                        (comp[-1]+.055,neck),(turb[0]-.055,neck),
                        (turb[0]-.024,hub_default[len(comp)][1]*.85)]
    # Merge coincident procedural anchors, keeping the downstream value.
    hub_default = sorted(dict(hub_default).items())
    # Independent unmeasured axial guesses may place a row on a narrow inlet or
    # nozzle shoulder. Keep its inferred drum below the local blade-tip surface
    # instead of emitting negative-height blades or changing an observed row.
    # These extra center stations affect only the unmeasured hub, never casing
    # contours, supplied stage counts or row locations.
    hub_nodes = dict(hub_default)
    for z in all_rows:
        hub_nodes[z] = _at(hub_default, z)
    hub_default = [(z, max(shaft / radius * 1.20, min(r,
                       (_at(core, z) - core_wall / radius * 2.1) * .86)))
                   for z, r in sorted(hub_nodes.items())]
    hub_anchors = _profile_stations(profile, "hub_radius", hub_default)
    hub = _curve(hub_anchors)
    parts = []
    def add(name, op, p, z=0., color=(.57, .61, .65, 1)):
        parts.append({"name": name, "operation": op, "parameters": p,
                      "position": [0, 0, z], "rotation": [0, 0, 0], "color": list(color)})
    def shell(name, contour, thickness, color):
        outline = [[r * radius, z * length] for z, r in contour]
        outline += [[r * radius - thickness, z * length] for z, r in reversed(contour)]
        if min(r for r, _ in outline) <= 0:
            raise ValueError("Casing wall must leave a positive inner radius")
        add(name, "revolve", {"profile": outline, "angle": 360}, color=color)

    def casing_between(name, exterior, interior, start, end, color):
        front = _profile_interval(exterior, start, end)
        back = _profile_interval(interior, start, end)
        if any(abs(a - b) > 1e-12 or inside >= outside
               for (a, outside), (b, inside) in zip(front, back, strict=True)):
            raise ValueError("Separate-flow casing surfaces must enclose a positive wall")
        outline = [[r * radius, z * length] for z, r in front]
        outline += [[r * radius, z * length] for z, r in reversed(back)]
        add(name, "revolve", {"profile": outline, "angle": 360}, color=color)

    if separate_flow:
        for name, start, end, color in (
                ("inlet_lip", 0., .035, (.72, .77, .80, 1)),
                ("outer_casing", .035, .30, (.38, .45, .49, 1)),
                ("outer_casing_bypass", .30, .53, (.44, .50, .53, 1)),
                ("bypass_nozzle", .53, .61, (.53, .58, .60, 1))):
            casing_between(name, nacelle_outer, nacelle_inner, start, end, color)
        for name, start, end, color in (
                ("core_cowl", .164, .86, (.44, .46, .45, 1)),
                ("exhaust_nozzle_outer", .86, 1., (.57, .55, .50, 1))):
            casing_between(name, cowl_outer, cowl_inner, start, end, color)
    elif fan_z is not None:
        fan_end = min(.87, max(.20, fan_z + .085))
        aft_start = min(.94, max(fan_end + .03, turb[0] - .030 if turb else .74))
        for name, left, right, color in (
                ("outer_casing", 0, fan_end, (.24, .30, .37, 1)),
                ("outer_casing_bypass", fan_end, aft_start, (.28, .34, .41, 1)),
                ("outer_casing_aft", aft_start, 1, (.22, .27, .34, 1))):
            shell(name, _profile_interval(outer, left, right), wall, color)
    else:
        shell("outer_casing", outer, wall, (.24, .30, .37, 1))
    if comp and turb:
        gap = turb[0] - comp[-1]
        combustion_start = comp[-1] + min(.035, gap / 3)
        turbine_start = turb[0] - min(.035, gap / 3)
        for name, left, right, color in (
                ("core_casing", core[0][0], combustion_start, (.37, .42, .48, 1)),
                ("core_casing_combustion", combustion_start, turbine_start, (.43, .41, .39, 1)),
                ("core_casing_turbine", turbine_start, core[-1][0], (.38, .40, .43, 1))):
            shell(name, _profile_interval(core, left, right), core_wall, color)
    else:
        shell("core_casing", core, core_wall, (.37, .42, .48, 1))
    # The inlet rim is thickened inward and uses a rounded cross-section. Its
    # external edge remains on the supplied contour, so it cannot inflate D.
    if not separate_flow:
        lip_z = min(.026, (outer_anchors[1][0] - outer_anchors[0][0]) * .6)
        lip_curve = [(lip_z * i / 12, _at(outer, lip_z * i / 12)) for i in range(13)]
        lip_outline = [[r * radius - wall * .15, z * length] for z, r in lip_curve]
        lip_outline += [[r * radius - wall * (.9 + 1.8 * math.sin(math.pi * i / 12)), z * length]
                        for i, (z, r) in reversed(list(enumerate(lip_curve)))]
        add("inlet_lip", "revolve", {"profile": lip_outline, "angle": 360}, color=(.74, .77, .79, 1))
    add("main_shaft", "cylinder", {"radius": shaft, "height": length * .79}, length * .13, (.46, .49, .51, 1))
    drum_profile = [[r * radius, z * length] for z, r in hub]
    drum_profile += [[shaft * 1.025, hub[-1][0] * length], [shaft * 1.025, hub[0][0] * length]]
    if any(r * radius <= shaft * 1.03 for _, r in hub):
        raise ValueError("Hub profile must contain the shaft")
    add("core_rotor_drum", "revolve", {"profile": drum_profile, "angle": 360}, color=(.43, .47, .5, 1))

    def airfoils(name, z, root, tip, chord, tip_chord, count, stagger, tip_stagger, camber, sweep=0, lean=0, color=(.52, .62, .69, 1)):
        if root >= tip:
            raise ValueError(f"No positive annular flow span for {name}")
        add(name, "airfoil_blade_row", {"root_radius": root, "tip_radius": tip,
            "root_chord": chord, "tip_chord": tip_chord, "thickness_ratio": .095,
            "camber_ratio": camber, "stagger_root_deg": stagger,
            "stagger_tip_deg": tip_stagger, "sweep": sweep, "lean": lean, "count": count}, z * length, color)
    if fan_z is not None:
        fan_tip = (_at(outer, fan_z) * radius - wall * 2) * .968
        if separate_flow:
            # Clear the narrowest inlet throat across the blade's axial chord.
            fan_tip = min(r for z, r in nacelle_inner if z <= .30) * radius * .973
        fan_root = max(shaft * 1.8,fan_tip*.44)
        airfoils("fan_rotor", fan_z, fan_root, fan_tip, min(length * .073, radius * .34),
                 min(length * .084, radius * .46), recipe["fan_blade_count"], 65, 55, .065,
                 min(length * .004, radius * .025), radius * .045, (.62, .70, .77, 1))
        if separate_flow:
            add("fan_disk", "tube", {"outer_radius": fan_root, "inner_radius": shaft,
                                     "height": length * .024}, (fan_z - .008) * length, (.43, .49, .54, 1))
            stator_z = .267
            airfoils("fan_stator", stator_z, (_at(cowl_outer, stator_z) + .004) * radius,
                     (_at(nacelle_inner, stator_z) - .017) * radius, min(.030*length, .16*radius),
                     min(.021*length, .11*radius), min(64, recipe["fan_blade_count"] + 6), -22, -11,
                     -.04, color=(.49, .54, .55, 1))
        else:
            front = max(.018, fan_z - .078)
            spinner = [(front, .002), (front + (fan_z - front) * .25, fan_root / radius * .43),
                       (front + (fan_z - front) * .64, fan_root / radius * .85), (fan_z + .025, fan_root / radius)]
            spinner_profile = [[r * radius, z * length] for z, r in _curve(spinner)]
            spinner_profile += [[0, (fan_z + .025) * length], [0, front * length]]
            add("inlet_spinner", "revolve", {"profile": spinner_profile, "angle": 360}, color=(.64, .69, .72, 1))
            add("fan_disk", "cylinder", {"radius": fan_root + radius * .012, "height": length * .024},
                (fan_z - .008) * length, (.43, .49, .54, 1))

    for label, locations, count, color in (("compressor", comp, recipe["compressor_blade_count"], (.32, .49, .54, 1)),
                                          ("turbine", turb, recipe["turbine_blade_count"], (.59, .38, .20, 1))):
        for i, z in enumerate(locations):
            pitch = min([abs(z - other) for other in locations if other != z] or [.09])
            tip = _at(core, z) * radius - core_wall * 2.1
            root = _at(hub, z) * radius - radius * .006
            chord = min(length * pitch * .43, length * .038, (tip - root) * .53)
            disc_height = min(length * .009, chord * .20)
            add(f"{label}_rotor_{i + 1}_disk", "tube", {"outer_radius": root + radius * .015,
                "inner_radius": shaft * 1.015, "height": disc_height}, z * length - disc_height / 2, color)
            sign = 1 if label == "compressor" else -1
            airfoils(f"{label}_rotor_{i + 1}", z, root, tip, chord, chord * .83, count,
                     39 * sign, 20 * sign, .072 * sign, color=color)
            guide_z = z - min(pitch * (.50 if label=='compressor' else .31), .030 if label=='compressor' else .018)
            guide_tip = _at(core, guide_z) * radius - core_wall * .65
            guide_root = _at(hub, guide_z) * radius + radius * .015
            airfoils(f"{label}_stator_{i + 1}", guide_z, guide_root, guide_tip, chord * .63,
                     chord * .58, min(64, count + 4), -32 * sign, -18 * sign, -.065 * sign,
                     color=(.61, .64, .65, 1))

    if comp and turb:
        start, end = comp[-1] + .035, turb[0] - .035
        if end > start + .03:
            zs = [start, start + (end - start) * .12, start + (end - start) * .80, end]
            outer_liner = [(z, _at(core, z) * .82) for z in zs]
            inner_liner = [(z, max(_at(hub, z) + .04, _at(core, z) * .43)) for z in zs]
            shell("combustor_outer", _curve(outer_liner, 3), core_wall * .55, (.58, .43, .25, 1))
            shell("combustor_inner", _curve(inner_liner, 3), core_wall * .55, (.51, .41, .33, 1))
            # A closed annular dome connects both liners at their inlet.
            add("combustor_dome", "tube", {"outer_radius": outer_liner[0][1] * radius,
                "inner_radius": inner_liner[0][1] * radius, "height": max(.02, wall * .65)}, start * length, (.5, .4, .3, 1))
    tail_start = hub[-1][0]
    tail_end = .997 if separate_flow else .965
    if tail_start < (.993 if separate_flow else .96):
        taper_end = tail_end if separate_flow else 1.
        tail = [(tail_start, hub[-1][1]), (tail_start + (taper_end - tail_start) * .40, hub[-1][1] * .67), (tail_end, .004)]
        tail = sorted(dict(tail).items())
        shape = [[r * radius, z * length] for z, r in _curve(tail)]
        shape += [[0, tail[-1][0] * length], [0, tail[0][0] * length]]
        add("outlet_centerbody", "revolve", {"profile": shape, "angle": 360}, color=(.48, .49, .49, 1))
    assumptions = list(recipe.get("assumptions", [])) + [
        "Profiled engine geometry v3: supplied length, maximum diameter, stage counts and blade counts are retained exactly.",
        "Normalized sketch contour stations and row centers constrain meridional geometry when supplied. Missing contours and centerbody proportions use disclosed procedural defaults, not measured hidden geometry.",
        "External and core casing profiles use shape-preserving piecewise cubic samples. Separate 360-degree section bodies share axial faces on the same meridian. The split planes are concept defaults and retain the original measured silhouette.",
        "Wall thickness is min(1.8% maximum radius, 0.6% length); core walls are 72% of that wall. The inlet lip thickens inward without increasing the supplied maximum diameter.",
        "The continuous rotor drum, connecting shaft, fan disk, rounded spinner, liner walls, annular dome and exhaust centerbody are assumed concept geometry. Unmeasured shaft and drum radii are limited to fit the narrowest local core rotor passage.",
        "Blade sections use a cambered NACA-like thickness law with five spanwise loft sections, 9.5% thickness/chord, illustrative stagger, twist and sweep. No aerodynamic design or manufacturing performance is certified.",
        "Each supplied compressor/turbine rotor row receives one assumed upstream counter-staggered guide row, with four extra vanes capped at 64. These guide rows are not extra inferred rotor stages.",
        "Colors distinguish components; they do not assert materials. Hidden passages, fuel injectors, bearings, cooling, clearance, loads and assembly interference require separate engineering design.",
    ]
    if separate_flow:
        assumptions.insert(0, "Unmeasured installed turbofan uses separate-flow nacelle, fan exit and annular core exhaust. "
                           f"Terminal core cowl radius is {cowl_outer[-1][1]:.3f} of the maximum nacelle radius.")
    from .blade_design import refine_engine_rotors
    spec = refine_engine_rotors({"name": recipe["name"], "units": "mm", "assumptions": assumptions[:32], "parts": parts},
                               short_cowl=bool(profile and profile.get("short_cowl_cutaway")))
    if separate_flow:
        _seat_spinner(spec, length)
    elif profile and profile.get("short_cowl_cutaway"):
        spec["parts"] = [part for part in spec["parts"] if part["name"] != "inlet_spinner"]
        _seat_spinner(spec, length, cutaway=True)
    return spec


def _seat_spinner(spec, length, *, cutaway=False):
    """Mount the spinner on the shaft just ahead of its dished disk boss."""
    parts = {part["name"]: part for part in spec["parts"]}
    disk = parts["fan_disk"]
    disk_profile = disk["parameters"]
    # The spline-sided disk face can bow slightly ahead of its nominal boss plane.
    # A small axial clearance preserves separate solids while the shaft bridges it.
    seat = disk["position"][2] - disk_profile["hub_thickness"] / 2 - .008 * disk_profile["rim_width"]
    nose = (.022 if cutaway else .009) * length
    if seat <= nose:
        raise ValueError("Turbofan dimensions leave no inlet space ahead of the fan disk")
    bore = disk_profile["bore_radius"]
    rim = disk_profile["root_radius"] - disk_profile["rim_radial_depth"]
    boss = min(rim*.70, max(bore*1.5, (bore + rim)*.34))
    if cutaway:
        boss = rim*.948
        seat = disk["position"][2] - disk_profile["rim_width"]*.516
    anchors = [(nose, boss*.005), (nose + (seat-nose)*.24, boss*.51),
               (nose + (seat-nose)*.65, boss*.88), (seat, boss)]
    shape = [[radius, z] for z, radius in _curve(anchors)] + [[0, seat], [0, nose]]
    shaft = parts["main_shaft"]
    downstream = shaft["position"][2] + shaft["parameters"]["height"]
    shaft["position"][2] = seat
    shaft["parameters"]["height"] = downstream - seat
    spec["parts"].append({"name": "inlet_spinner", "operation": "revolve", "parameters": {"profile": shape, "angle": 360},
                          "position": [0, 0, 0], "rotation": [0, 0, 0], "color": [.66, .71, .74, 1]})
