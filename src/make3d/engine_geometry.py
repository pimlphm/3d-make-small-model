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
    core = _curve(core_anchors)
    # The inner radial surface is a radial offset, a clearly disclosed wall rule.
    wall = min(radius * .018, length * .006)
    core_wall = wall * .72
    for z, r in core:
        if r * radius + wall >= _at(outer, z) * radius - wall:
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
    hub_default = [(max(.04, core[0][0] - .05), .19), (all_rows[0], .175),
                   (comp[-1] if comp else all_rows[0] + .02, .145),
                   (turb[0] if turb else all_rows[-1] + .02, .095),
                   (min(.94, all_rows[-1] + .06), .075)]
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
                       (_at(core, z) - core_wall / radius * 2.1) * .67)))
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
    shell("outer_casing", outer, wall, (.24, .30, .37, 1))
    shell("core_casing", core, core_wall, (.37, .42, .48, 1))
    # The inlet rim is thickened inward and uses a rounded cross-section. Its
    # external edge remains on the supplied contour, so it cannot inflate D.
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
        fan_root = max(shaft * 1.8, radius * .18)
        fan_tip = (_at(outer, fan_z) * radius - wall * 2) * .968
        airfoils("fan_rotor", fan_z, fan_root, fan_tip, min(length * .073, radius * .34),
                 min(length * .084, radius * .46), recipe["fan_blade_count"], 65, 55, .065,
                 min(length * .004, radius * .025), radius * .045, (.62, .70, .77, 1))
        # Rounded ogive spinner and short fan disk meet instead of floating.
        front = max(.018, fan_z - .078)
        spinner = [(front, .002), (front + (fan_z - front) * .25, fan_root / radius * .43),
                   (front + (fan_z - front) * .64, fan_root / radius * .85), (fan_z + .025, fan_root / radius)]
        spinner_profile = [[r * radius, z * length] for z, r in _curve(spinner)]
        spinner_profile += [[0, (fan_z + .025) * length], [0, front * length]]
        add("inlet_spinner", "revolve", {"profile": spinner_profile, "angle": 360}, color=(.64, .69, .72, 1))
        add("fan_disk", "cylinder", {"radius": fan_root + radius * .012, "height": length * .024}, (fan_z - .008) * length, (.43, .49, .54, 1))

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
            guide_z = z - min(pitch * .31, .018)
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
    if tail_start < .96:
        tail = [(tail_start, hub[-1][1]), (tail_start + (1 - tail_start) * .40, hub[-1][1] * .67), (.965, .004)]
        tail = sorted(dict(tail).items())
        shape = [[r * radius, z * length] for z, r in _curve(tail)]
        shape += [[0, tail[-1][0] * length], [0, tail[0][0] * length]]
        add("outlet_centerbody", "revolve", {"profile": shape, "angle": 360}, color=(.48, .49, .49, 1))
    assumptions = list(recipe.get("assumptions", [])) + [
        "Profiled engine geometry v3: supplied length, maximum diameter, stage counts and blade counts are retained exactly.",
        "Normalized sketch contour stations and row centers constrain meridional geometry when supplied. Missing contours and centerbody proportions use disclosed procedural defaults, not measured hidden geometry.",
        "External and core casing profiles use shape-preserving piecewise cubic samples. Closed full-circle B-reps remain complete; the viewer alone clips selected casing meshes for cutaway inspection.",
        "Wall thickness is min(1.8% maximum radius, 0.6% length); core walls are 72% of that wall. The inlet lip thickens inward without increasing the supplied maximum diameter.",
        "The continuous rotor drum, connecting shaft, fan disk, rounded spinner, liner walls, annular dome and exhaust centerbody are assumed concept geometry. Unmeasured shaft and drum radii are limited to fit the narrowest local core rotor passage.",
        "Blade sections use a cambered NACA-like thickness law with five spanwise loft sections, 9.5% thickness/chord, illustrative stagger, twist and sweep. No aerodynamic design or manufacturing performance is certified.",
        "Each supplied compressor/turbine rotor row receives one assumed upstream counter-staggered guide row, with four extra vanes capped at 64. These guide rows are not extra inferred rotor stages.",
        "Colors distinguish components; they do not assert materials. Hidden passages, fuel injectors, bearings, cooling, clearance, loads and assembly interference require separate engineering design.",
    ]
    return validate_cad({"name": recipe["name"], "units": "mm", "assumptions": assumptions[:32], "parts": parts})
