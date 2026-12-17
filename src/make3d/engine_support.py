"""Fit shaft bearings and casing frames into the unoccupied axial bays.

Only measured envelope radii and row stations are constraints. Additional
supports are an explicitly inferred radial installation. All bearing seats
are evaluated on the B-rep after the master rows have been trimmed and copied.
"""
from copy import deepcopy
import json
import math
from pathlib import Path

from .cad import validate_cad
from .engine_geometry import _at, _profile_interval

_SPOOLS = (("main_shaft", "lp", "主轴"), ("high_pressure_shaft", "hp", "高压轴"),
           ("intermediate_pressure_shaft", "ip", "中压轴"))
_SHELLS = {"outer_casing", "outer_casing_bypass", "outer_casing_aft", "core_casing",
           "core_casing_turbine", "core_cowl", "exhaust_nozzle_outer", "bypass_duct",
           "exhaust_casing", "outer_cover", "core_cover"}
_STEEL = [.61, .68, .72, 1]
_SEAT = [.36, .45, .53, 1]
_SUPPORT = [.42, .58, .60, 1]
_FLANGE = [.55, .62, .67, 1]


def _part(name, op, params, z=0, color=_STEEL, cuts=None):
    item = dict(name=name, operation=op, parameters=params, position=[0, 0, z],
                rotation=[0, 0, 0], color=color)
    if cuts:
        item["cuts"] = cuts
    return item


def _cut(op, params, z=0):
    return dict(operation=op, parameters=params, position=[0, 0, z], rotation=[0, 0, 0])


def _surface(shell, inside=False):
    points = shell["parameters"]["profile"]
    if shell["name"] in ("outer_cover", "core_cover"):
        # Legacy straight/tapered shells start and end at the inside.
        points = [points[1], points[2], points[3], points[0]]
    mid = len(points) // 2
    origin = shell["position"][2]
    return sorted((z + origin, r) for r, z in (points[mid:] if inside else points[:mid]))


def _layers(groups, z):
    shells = []
    for name, shell in groups.items():
        if name in _SHELLS:
            rail = _surface(shell)
            if rail[0][0] < z < rail[-1][0]:
                shells.append(shell)
    return sorted(shells, key=lambda s: _at(_surface(s), z))


def _tube(name, ri, ro, z, width, color):
    return _part(name, "tube", dict(inner_radius=ri, outer_radius=ro, height=width),
                 z-width/2, color)


def _trim(row, rail, tip):
    """Trim the loft master against an exact copy of the conical seat."""
    p = row["parameters"]
    z = row["position"][2]
    h = .64 * max(p["root_chord"], p["tip_chord"]) + abs(p["sweep"])
    if z-h < rail[0][0] or z+h > rail[-1][0]:
        raise ValueError("导叶或支板的轴向包络超出机匣座面")
    section = _profile_interval(rail, z-h, z+h)
    low, high = min(r for _,r in section), max(r for _,r in section)
    # Stock must extend beyond the whole seat before boolean cutting, including
    # the tangential width of the root chord.
    if tip:
        p["tip_radius"] = high*1.018
        back = high*1.3
    else:
        reach = p["root_chord"]*(.55*abs(math.sin(math.radians(p["stagger_root_deg"]))) + .18)
        p["root_radius"] = math.sqrt(low*low-reach*reach)*.985
        back = 0.
    profile = [[r, x-z] for x,r in section] + [[back,h], [back,-h]]
    row.setdefault("cuts", []).append(_cut("revolve", dict(profile=profile, angle=360)))


def _airfoils(name, root, tip, z, width, guide=False):
    p = dict(root_radius=_at(root,z), tip_radius=_at(tip,z), root_chord=width, tip_chord=.82*width,
             thickness_ratio=.12 if guide else .22, camber_ratio=-.035 if guide else 0.,
             stagger_root_deg=-23 if guide else 0., stagger_tip_deg=-11 if guide else 0.,
             sweep=0., lean=0., count=18 if guide else 8)
    row = _part(name, "airfoil_blade_row", p, z, _SUPPORT)
    _trim(row, root, False)
    _trim(row, tip, True)
    return row


def _mount(name, shell, z, width, maximum):
    seat = _profile_interval(_surface(shell), z-width/2, z+width/2)
    base = max(r for _,r in seat)
    depth = min(.043*maximum, maximum-base)
    if depth < .10:
        raise ValueError("安装环没有可用的径向厚度")
    edge = base + depth
    profile = [[r, x] for x,r in seat] + [[edge, z+width/2], [edge, z-width/2]]
    holes = _cut("cylinder_row", dict(radius=depth*.215, orbit_radius=base+.5*depth,
                                     height=width*2, count=12), z-width)
    return _part(name, "revolve", dict(profile=profile, angle=360), color=_FLANGE, cuts=[holes])


def _frame(parts, groups, prefix, shaft, z, width, maximum):
    layers = _layers(groups, z)
    bore = shaft["parameters"].get("radius") or shaft["parameters"]["outer_radius"]
    wall = _surface(layers[0], True)
    radial = min(r for _,r in _profile_interval(wall, z-width/2, z+width/2)) - bore
    unit = min(.22*bore, .14*radial, .40*width)
    if unit <= .06 or width <= .1:
        raise ValueError("支承处轴向或径向净空不足")
    orbit = bore + 1.6*unit
    roller = .6*unit
    ro = bore + 3.2*unit
    housing = ro + unit
    parts.extend([
        _tube(prefix+"_bearing_inner_race", bore, orbit-roller, z, .84*width, _STEEL),
        _part(prefix+"_rollers", "cylinder_row", dict(orbit_radius=orbit, radius=roller,
              height=.65*width, count=14), z-.325*width, [.75,.64,.42,1]),
        _tube(prefix+"_bearing_outer_race", orbit+roller, ro, z, .84*width, _STEEL),
        _tube(prefix+"_bearing_housing", ro, housing, z, width, _SEAT),
    ])
    root = [(z-width, housing), (z+width, housing)]
    for index, shell in enumerate(layers):
        tip = _surface(shell, True)
        span = _at(tip,z)-_at(root,z)
        if span <= .01:
            raise ValueError("嵌套机匣之间的支承空间不足")
        guide = (index == len(layers)-1 and index > 0 and prefix=="lp_front"
                 and "fan_disk" in groups and "fan_stator" not in groups)
        name = "fan_stator" if guide else f"{prefix}_strut_{index}"
        parts.append(_airfoils(name, root, tip, z, min(width*.72, span*1.45), guide))
        root = _surface(shell)
    parts.append(_mount(prefix+"_mount", layers[-1], z, width*.79, maximum))


def _stations(groups, start, end, count, radius, rear):
    """Choose a bay away from shell section breaks and existing fasteners."""
    cuts = [start, end]
    excluded = []
    for name, item in groups.items():
        if name in _SHELLS:
            rail = _surface(item)
            cuts.extend(z for z in (rail[0][0],rail[-1][0]) if start<z<end)
        if name.startswith("flange_") and item["operation"]=="revolve":
            zs = [z for _,z in item["parameters"]["profile"]]
            excluded.append((min(zs)-.018*radius,max(zs)+.018*radius))
        if name in ("frame_strut_front", "fan_stator"):
            half = item["parameters"]["root_chord"]*.65
            excluded.append((item["position"][2]-half,item["position"][2]+half))
    for a,b in excluded:
        cuts.extend(z for z in (a,b) if start<z<end)
    cuts = sorted(set(cuts))
    candidates = []
    # Prefer a seat on a single conical face. A skin that changes slope across
    # the chord can create a hairline junction exactly at the section break.
    spans = [(a,b,False) for a,b in zip(cuts,cuts[1:])]
    for a,b in zip(cuts,cuts[1:]):
        knots = {a,b}
        for shell in _layers(groups,(a+b)/2):
            knots.update(x for x,_ in _surface(shell) if a<x<b)
        knots = sorted(knots)
        spans.extend((x,y,True) for x,y in zip(knots,knots[1:]))
    for left,right,straight in spans:
        z=(left+right)/2
        layers = _layers(groups,z)
        if not layers or any(a<z<b for a,b in excluded):
            continue
        if layers[0]["name"] not in ("core_casing","core_casing_turbine","core_cover"):
            continue
        width = min(.073*radius, .70*(right-left)/count)
        centers = [z + (i-(count-1)/2)*width*1.16 for i in range(count)]
        if rear:
            centers.reverse()
        min_clearance=min(radius-_at(_surface(layers[-1]),x+sign*.4*width)
                          for x in centers for sign in (-1,1))
        if min_clearance>.10:
            slope=max(abs(_at(_surface(layer),right)-_at(_surface(layer),left))/(right-left)
                      for layer in layers)
            score = width/(1+slope) * (1.6 if straight else 1)
            candidates.append((score,width,centers))
    if not candidates:
        raise ValueError("轴端没有可容纳承力框架的连续机匣段")
    return max(candidates)[1:]


def _guides(groups):
    """Fit inferred guide vanes to their local inner casing at all chord stations."""
    for name, guide in groups.items():
        if not name.startswith(("compressor_stator_", "turbine_stator_", "fan_stator")):
            continue
        p = guide["parameters"]
        z = guide["position"][2]
        layers = _layers(groups, z)
        if not layers:
            continue
        shell = layers[-1] if name == "fan_stator" else layers[0]
        rail = _surface(shell,True)
        if shell["name"] not in ("core_casing", "core_casing_turbine") and name != "fan_stator":
            continue
        room = min(z-rail[0][0], rail[-1][0]-z)
        if room <= .1:
            continue
        scale = min(1., 1.4*room/max(p["root_chord"],p["tip_chord"]))
        for key in ("root_chord","tip_chord"):
            p[key] *= scale
        _trim(guide, rail, True)
        if name == "fan_stator" and len(layers)>1:
            _trim(guide, _surface(layers[-2]), False)


def _prepare_rotor(parts, groups, length, radius):
    """Fit the disk bores to one sleeve or the outer of nested shafts."""
    from .engine_geometry import _seat_spinner
    shaft = groups["main_shaft"]
    journal = shaft["parameters"]["radius"]
    fan = groups["fan_disk"]
    fan["parameters"]["bore_radius"] = journal
    if "inlet_spinner" in groups:
        parts.remove(groups["inlet_spinner"])
        _seat_spinner({"parts":parts}, length)
    # A radial root is machined to bear on the nominal disk OD. Leaving the
    # buried cap of a free-standing blade in place would count material twice.
    for row in parts:
        if row["operation"]=="profiled_blade_row":
            p = row["parameters"]
            if row["name"]=="fan_rotor":
                # Extra buried stock keeps the curved root trim off the loft seam.
                p["root_embed"] *= 1.5
            row["cuts"]=[_cut("cylinder",dict(radius=p["root_radius"],height=2*radius),-radius)]
    wheels = sorted((p for p in parts if p["operation"]=="aero_disk" and p!=fan),
                    key=lambda p:p["position"][2])
    front, rear = wheels[0], wheels[-1]
    left = front["position"][2] - .52*front["parameters"]["rim_width"]
    right = rear["position"][2] + .52*rear["parameters"]["rim_width"]
    # Preserve a real positive hub, including on a strongly tapered exhaust.
    limit = min((p["parameters"]["root_radius"]-p["parameters"]["rim_radial_depth"])*.66 for p in wheels)
    drum = groups["core_rotor_drum"]
    if "high_pressure_shaft" in groups:
        parts.remove(drum)
        outer = groups.get("intermediate_pressure_shaft", groups["high_pressure_shaft"])
        bore = outer["parameters"]["outer_radius"]
    else:
        bore = min(1.42*journal,limit)
        if bore <= journal*1.01:
            raise ValueError("最小轮盘轴颈不能容纳独立轴套")
        drum.update(operation="tube", position=[0,0,left], parameters=dict(inner_radius=journal,
                    outer_radius=bore, height=right-left))
    if bore > limit:
        raise ValueError("套轴外径与轮盘内孔冲突")
    for wheel in wheels:
        wheel["parameters"]["bore_radius"] = bore
    # Keep the stationary nozzle plug aft of the last journal. The bounding
    # contour is preserved downstream of the shifted mounting face.
    cap = groups.get("outlet_centerbody")
    shaft_end=shaft["position"][2]+shaft["parameters"]["height"]
    if cap:
        shape = cap["parameters"]["profile"]
        stop = shape[-2][1]
        shaft_end = min(shaft_end, right+.66*(stop-right))
        shaft_end = max(shaft_end, right+.28*(stop-right))
        if not right < shaft_end < stop:
            raise ValueError("排气锥与后轮盘之间没有有效轴颈")
        shaft["parameters"]["height"]=shaft_end-shaft["position"][2]
        if shape[0][1] < shaft_end:
            first=shape[0][1]
            for point in shape:
                point[1]=stop-(stop-point[1])*(stop-shaft_end)/(stop-first)
    start = fan["position"][2]+.55*fan["parameters"]["rim_width"]
    guide = groups.get("compressor_stator_1")
    if guide:
        left = min(left,guide["position"][2]-.67*guide["parameters"]["root_chord"])
    return start,left,right,shaft_end


def _fit_axial(parts, groups):
    """Use the two non-bladed annuli of a compressor-only or turbine-only drawing."""
    shaft = groups["main_shaft"]
    start = shaft["position"][2]
    end = start + shaft["parameters"]["height"]
    journal = shaft["parameters"]["radius"]
    outer = _surface(groups["outer_cover"])
    radius, length = outer[0][1], outer[-1][0]
    core = _surface(groups["core_cover"], True)
    casing_bore = core[0][1]
    if "inlet_spinner" in groups:
        groups["inlet_spinner"]["parameters"].update(radius_top=journal, height=start)
    if "outlet_centerbody" in groups:
        tail = groups["outlet_centerbody"]
        tail["position"][2]=end
        tail["parameters"].update(radius_bottom=journal, height=length-end)
    left,right=end,start
    for name,row in groups.items():
        if row["operation"]!="blade_row" or not name.endswith("_blades"):
            continue
        base=name[:-7]
        hub=groups[base+"_hub"]["parameters"]
        hub["inner_radius"]=journal
        rotor=row["parameters"]
        z=row["position"][2]
        chord=rotor["chord"]
        row["cuts"]=[_cut("cylinder",dict(radius=hub["outer_radius"],height=2*chord),-chord)]
        right=max(right,z+.60*chord)
        guide=groups[base+"_guide"]
        p=guide["parameters"]
        # The guide fits upstream of the rotor. Long unsupported pitch
        # estimates may otherwise place it outside the straight core shell.
        gz=max(guide["position"][2], core[0][0]+.5*(z-core[0][0]))
        gap=z-.56*chord-gz
        if gap<=.03:
            gz=z-.88*chord
            gap=.32*chord
        if gz<=core[0][0]:
            raise ValueError("静叶超出内机匣")
        guide["position"][2]=gz
        p["chord"]=min(p["chord"],1.60*gap,1.40*(gz-core[0][0]))
        p["thickness"]=p["chord"]*.08
        p["tip_radius"]=casing_bore*1.02
        p["root_radius"]=hub["outer_radius"]+.008*radius
        guide["cuts"]=[_cut("tube", dict(inner_radius=casing_bore,outer_radius=casing_bore*1.2,
                                         height=2*p["chord"]),-p["chord"])]
        left=min(left,gz-.62*p["chord"])
    for a,b,side in ((max(start,core[0][0]),left,"front"),(right,min(end,core[-1][0]),"rear")):
        if b<=a:
            raise ValueError("静子机匣缺少轴向支承空间")
        width,centers=_stations(groups,a,b,1,radius,side=="rear")
        _frame(parts,groups,"lp_"+side,shaft,centers[0],width,radius)


def _fit(spec):
    parts = spec["parts"]
    # The oblique-image pipeline used paired envelope rings as placeholders.
    # Actual bearings replace them only on success (the caller works on a copy).
    parts[:] = [p for p in parts if not p["name"].startswith("bearing_")]
    groups = {p["name"]:p for p in parts}
    if "outer_cover" in groups:
        return _fit_axial(parts,groups)
    radius=max(r for r,z in groups["outer_casing"]["parameters"]["profile"])
    length=max(max(z for r,z in item["parameters"]["profile"]) for name,item in groups.items()
               if name in _SHELLS or name=="outlet_centerbody")
    shafts=[(shaft,code) for shaft,code,_ in _SPOOLS if shaft in groups]
    start,left,right,end=_prepare_rotor(parts,groups,length,radius)
    if not start < left < right < end:
        raise ValueError("前后轴承与原有叶排的净空不足")
    front_w,front_z = _stations(groups, start, left, len(shafts), radius, False)
    rear_w,rear_z = _stations(groups, right, end, len(shafts), radius, True)
    _guides(groups)
    for i,(name,code) in enumerate(shafts):
        shaft = groups[name]
        if i:
            shaft["position"][2]=front_z[i]-.5*front_w
            shaft["parameters"]["height"]=rear_z[i]+.5*rear_w-shaft["position"][2]
        _frame(parts, groups, code+"_front", shaft, front_z[i], front_w, radius)
        _frame(parts, groups, code+"_rear", shaft, rear_z[i], rear_w, radius)


def complete_engine(spec):
    """Keep the measured geometry unchanged if a pair of seats will not fit."""
    if any(item["name"] == "lp_front_bearing_inner_race" for item in spec["parts"]):
        return spec
    result = deepcopy(spec)
    try:
        _fit(result)
        result["assumptions"].append("前后轴承座、滚子、承力支板及带孔安装环按可用轴段补形。内外圈与机匣连通性由实体校验，材料、游隙、预紧与安装刚度尚未核实。")
        return validate_cad(result)
    except ValueError as exc:
        note = "未补出完整的承力框架，保留原轮廓，支承仍需核实。" + str(exc)[:300]
        return {**spec,"assumptions":[*spec["assumptions"][:31],note]}


def routes_for(spec):
    groups={p["name"]:p for p in spec["parts"]}
    routes=[]
    for shaft,code,label in _SPOOLS:
        for side,location in (("front","前"),("rear","后")):
            prefix=code+"_"+side
            inner=prefix+"_bearing_inner_race"
            if inner not in groups:
                continue
            bearing=groups[inner]
            z=bearing["position"][2]+bearing["parameters"]["height"]/2
            path=[shaft,inner,prefix+"_rollers",prefix+"_bearing_outer_race",prefix+"_bearing_housing"]
            for i,layer in enumerate(_layers(groups,z)):
                web=f"{prefix}_strut_{i}"
                path.extend([web if web in groups else "fan_stator",layer["name"]])
            path.append(prefix+"_mount")
            routes.append(dict(shaft=shaft,label=label+location+"支承",station_mm=z,groups=path))
    return routes


def update_coverage(spec, coverage):
    """Keep annotations separate from added supports and retire envelope IDs."""
    paths = routes_for(spec)
    if not paths:
        return
    ids = [group for path in paths for group in path["groups"][1:5]]
    for item in coverage["component_coverage"]:
        if item["family"] != "bearing":
            continue
        requested = item["requested_count_range"]
        item.update(geometry_groups=ids, representation="inferred-bearing-stations",
                    generated_family_instance_count=len(paths),
                    count_range_satisfied=requested[0]<=len(paths)<=requested[1]
                    if len(requested)==2 and item["count_unit"]=="instances" else None)
    for record in coverage["parameter_ledger"]:
        if record["parameter"] == "bearing_housings":
            record.update(source="inferred-free-shaft-stations", used=len(paths),
                          details=[dict(members=p["groups"][1:5], center_z_mm=p["station_mm"]) for p in paths],
                          limitation="Bearing fits and stations are inferred. Support stiffness is not measured.")
    coverage["unrepresented_visible_components"] = [
        row["component_id"] for row in coverage["component_coverage"]
        if row["evidence_status"]=="observed" and not row["geometry_groups"]]


def export_engine(spec, destination):
    from .cad import export_cad
    from .load_path import audit_routes
    routes=routes_for(spec)
    if not routes:
        return export_cad(spec, destination, part_steps=True)

    def validate(parts):
        return {"load_paths":audit_routes(parts,routes)}

    return export_cad(spec, destination, part_steps=True, parts_validator=validate)


def read_paths(files):
    if "report" not in files:
        return []
    report=json.loads(Path(files["report"]).read_bytes())
    return report.get("assembly_geometry",{}).get("load_paths",[])

