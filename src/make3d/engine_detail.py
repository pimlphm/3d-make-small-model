"""Evidence-linked engine concepts for oblique references, never exact single-view CAD recovery."""
from __future__ import annotations

import math
from .cad import validate_cad
from .engine_geometry import compile_engine_geometry, _curve, _at, _profile_interval


FAMILY_PREFIXES = {
    'fan_rotor': ['fan_rotor','fan_disk'], 'spinner':['inlet_spinner'],
    'compressor_rotor':['compressor_rotor'], 'compressor_stator':['compressor_stator'],
    'turbine_rotor':['turbine_rotor'], 'turbine_stator':['turbine_stator'],
    'combustor':['combustor_'], 'shaft':['main_shaft','high_pressure_shaft','intermediate_pressure_shaft'],
    'outer_casing':['outer_casing'], 'core_casing':['core_casing'],
    'inlet_lip':['inlet_lip'], 'bypass_duct':['bypass_duct','bypass_nozzle'],
    'bearing':['bearing_'],
    'exhaust_nozzle':['exhaust_casing','outlet_centerbody'],
    'flange':['flange_'], 'piping':['external_pipe_'], 'strut':['frame_strut_'],
}


def _shows_long_nacelle(graph):
    """Use coarse evidence only to distinguish an installed cowl from an exposed engine."""
    visible = [part for part in graph["components"] if part["status"] == "observed"]
    shrouds = [part for part in visible if part["family"] in {"outer_casing", "bypass_duct"}]
    intervals = [part["axial_interval"] for part in shrouds if part["axial_interval"]]
    if intervals:
        return any(begin <= .29 and end >= .61 for begin, end in intervals)
    # A long shroud should extend clearly downstream past the fan and over the
    # compressor. Image boxes only choose the variant and never supply radii.
    fan = next((part["bbox"] for part in visible if part["family"] == "fan_rotor" and part["bbox"]), [])
    turbine = next((part["bbox"] for part in visible if part["family"] == "turbine_rotor" and part["bbox"]), [])
    if not (fan and turbine):
        return False
    right = graph["intake_side"] == "right"
    inlet = 1 - fan[2] if right else fan[0]
    exit_ = 1 - turbine[0] if right else turbine[2]
    span = exit_ - inlet
    if span < .20:
        return False
    for part in shrouds:
        if part["bbox"]:
            left, _, end, _ = part["bbox"]
            start, stop = (1 - end, 1 - left) if right else (left, end)
            if start <= inlet + .26 * span and inlet + .64 * span <= stop <= exit_ + .06 * span:
                return True
    return False


def _flange_interface(number, z, casing, length, radius, part):
    """Two seated annular members and coaxial through fasteners."""
    profile = casing["parameters"]["profile"]
    middle = len(profile) // 2
    on_cowl = casing["name"] in {"outer_casing", "bypass_duct", "bypass_nozzle"}
    surface = sorted((axial, radial) for radial, axial in (profile[middle:] if on_cowl else profile[:middle]))
    half_width = min(length * .0045, (z - surface[0][0]) * .8, (surface[-1][0] - z) * .8)
    width = radius * .045
    start, end = z - half_width, z + half_width
    seat_radii = [r for _, r in _profile_interval(surface, start, end)]
    edge = min(seat_radii) - width if on_cowl else max(seat_radii) + width
    if edge <= 0 or half_width < .01:
        raise ValueError("The flange needs a positive annular seat within its casing section")
    from .rotating_machines import _bores
    name = f"flange_{number}"
    orbit = edge + width/2 if on_cowl else edge - width/2
    shank = .0048*radius
    pattern = {"orbit_radius":orbit, "radius":shank, "count":24}
    for suffix, left, right, color in (
            ("", start, z, (.44, .49, .54, 1)), ("_mate", z, end, (.51, .54, .57, 1))):
        seat = [[r, axial] for axial, r in _profile_interval(surface, left, right)]
        outline = [*seat, [edge, right], [edge, left]]
        ring = part(name + suffix, "revolve", {"profile": outline, "angle": 360}, color=color)
        ring["cuts"] = [_bores(orbit, 1.12*shank, left-.1*half_width, 1.2*half_width, 24)]
    part(name+"_fasteners", "bolt_row", {**pattern, "grip":end-start}, [0,0,end], (.68,.71,.74,1))
    part(name+"_nuts", "nut_row", pattern, [0,0,start], (.38,.41,.43,1))
    return {"members": [name, name + "_mate", name + "_fasteners", name + "_nuts"], "casing": casing["name"],
            "plane_z_mm": z, "seating": "inside-cowl" if on_cowl else "outside-core",
            "evidence": "paired drilled flanges with through bolts and nuts, nominal thread envelopes"}


def _surface(casing, inside=False):
    points = casing["parameters"]["profile"]
    mid = len(points)//2
    return sorted((z,r) for r,z in (points[mid:] if inside else points[:mid]))


def _trim_frame(parts, radius):
    """Cut both ends against the actual two polyconic walls, including local taper."""
    by_name = {p["name"]:p for p in parts}
    strut = by_name.get("frame_strut_front")
    if not strut:
        return
    p = strut["parameters"]
    z = strut["position"][2]
    reach = .61*max(p["root_chord"],p["tip_chord"])
    strut["cuts"] = []
    for casing, outside in (("core_casing",False), ("bypass_duct",True)):
        rail = _surface(by_name[casing], inside=outside)
        seat = _profile_interval(rail, z-reach, z+reach)
        if outside:
            p["tip_radius"] = max(r for _,r in seat)+.018*radius
            back = 1.09*radius
        else:
            p["root_radius"] = min(r for _,r in seat)-.018*radius
            back = 0
        profile = [[r,x-z] for x,r in seat]+[[back,reach],[back,-reach]]
        strut["cuts"].append({"operation":"revolve","parameters":{"angle":360,"profile":profile},
                              "position":[0,0,0],"rotation":[0,0,0]})


def _pipe_seat(part, casing, name, angle, z, length, radius):
    """A short sector follows the casing surface. The pipe terminates on its outer land."""
    from .rotating_machines import _cylinder_cut
    rail = _surface(casing)
    half = min(.022*length, .65*(z-rail[0][0]), .65*(rail[-1][0]-z))
    if half <= .001:
        raise ValueError("Pipe boss lies beyond the casing.")
    seat = _profile_interval(rail, z-half, z+half)
    top = max(r for _,r in seat)+.03*radius
    profile = [[r,x] for x,r in seat]+[[top,z+half],[top,z-half]]
    part(name, "revolve", {"angle":9, "profile":profile}, rotation=[0,0,angle-4.5], color=(.36,.42,.49,1))
    return top, _cylinder_cut(top, 2*half, (0,0,z-half))


def _bearing_housings(groups, parts, part):
    """Represent observed bearing envelopes at unused main-shaft stations."""
    shaft = parts["main_shaft"]
    shaft_radius = shaft["parameters"]["radius"]
    z_start = shaft["position"][2]
    z_end = z_start + shaft["parameters"]["height"]
    drum_limits = [z for _, z in parts["core_rotor_drum"]["parameters"]["profile"]]
    fan = parts["fan_disk"]
    fan_end = fan["position"][2] + fan["parameters"]["rim_width"] / 2
    front = max(z_start, fan_end), min(drum_limits)
    rear = max(drum_limits), z_end
    intervals = [(a, b) for a, b in (front, rear) if b - a >= .08]
    known = [group["count_range"][0] for group in groups
             if group["count_basis"] in {"visible_complete", "annotation"}
             and group["count_range"] and group["count_range"][0] == group["count_range"][1]]
    exact = len(known) == len(groups)
    requested = sum(known) if exact else len(groups)
    # Rings are bounded by the clear seats in this concept drum. Keep an
    # unresolved observation visible when its reported count cannot fit.
    if exact and requested > len(intervals):
        intervals = []
    if requested == 1 and intervals:
        intervals = [max(intervals, key=lambda interval: interval[1]-interval[0])]
    details = []
    for index, (left, right) in enumerate(intervals[:requested], 1):
        length = min((right-left)*.65, shaft_radius*.95)
        if length < .02:
            continue
        center = (left+right)/2
        name = f"bearing_{index}"
        part(name + "_shaft_ring", "tube", {"outer_radius": shaft_radius*1.25, "inner_radius": shaft_radius,
                                            "height": length}, [0, 0, center-length/2], (.58, .62, .65, 1))
        part(name + "_housing", "tube", {"outer_radius": shaft_radius*1.85, "inner_radius": shaft_radius*1.45,
                                         "height": length}, [0, 0, center-length/2], (.35, .40, .47, 1))
        details.append({"members": [name + "_shaft_ring", name + "_housing"], "center_z_mm": center})
    return {"parameter": "bearing_housings", "source": "observed-family-procedural-envelope",
            "used": len(details), "requested": requested, "requested_count_exact": exact,
            "details": details, "exactly_measured": False,
            "limitation": "Shaft ring and housing locate an observed family concept; rolling elements, support connections and boundary conditions are unresolved."}


def _fit_cutaway_rotors(parts, length, radius):
    """Replace intersecting placeholder drums with a shaft sleeve and dished wheels."""
    from .cad import MAX_PARTS, MAX_SOLIDS
    from .rotating_machines import _cylinder_cut, _seated_airfoil

    groups = {part["name"]: part for part in parts}
    shaft = groups["main_shaft"]["parameters"]["radius"]
    # Seat the dome on the liners.
    if "combustor_dome" in groups:
        dome = groups["combustor_dome"]
        dome["position"][2] -= dome["parameters"]["height"]
    # Fit the reinforcement to the inlet casing's actual meridional vertices.
    wall = min(radius*.018, length*.006)
    if "inlet_lip" in groups:
        case = groups["outer_casing"]["parameters"]["profile"]
        lip = [[r-wall, z] for r, z in case[:4]]
        lip += [[r-wall*(1.14+1.65*math.sin(math.pi*i/3)), z]
                for i, (r, z) in reversed(list(enumerate(case[:4])))]
        groups["inlet_lip"]["parameters"]["profile"] = lip
    disks = [p for p in parts if p["operation"] == "aero_disk" and p["name"] != "fan_disk"]
    hub = min(.086*radius, min((p["parameters"]["root_radius"]-p["parameters"]["rim_radial_depth"])*.55
                               for p in disks))
    shaft_parts = [groups[key] for key in ("high_pressure_shaft", "intermediate_pressure_shaft") if key in groups]
    outside = max([shaft]+[p["parameters"]["outer_radius"] for p in shaft_parts])
    if hub > 1.01*outside:
        drum = groups["core_rotor_drum"]["parameters"]["profile"]
        start = min(z for _, z in drum)
        end = max(z for _, z in drum)
        # For nested shafts the outermost tube occupies the common axial span.
        inner = [[shaft, start]]
        for p in shaft_parts:
            z = p["position"][2]
            inner.extend([[inner[-1][0], z], [p["parameters"]["outer_radius"], z]])
        for i in reversed(range(len(shaft_parts))):
            p = shaft_parts[i]
            z = p["position"][2]+p["parameters"]["height"]
            inner.extend([[inner[-1][0], z], [shaft_parts[i-1]["parameters"]["outer_radius"] if i else shaft, z]])
        drum[:] = [[hub, end], [hub, start], *inner, [shaft, end]]
        for disk in disks:
            disk["parameters"]["bore_radius"] = hub
    groups["fan_disk"]["parameters"]["bore_radius"] = shaft
    for row in parts:
        if row["operation"] != "profiled_blade_row":
            continue
        p = row["parameters"]
        if row["name"] != "fan_rotor":
            index = int(row["name"].rsplit("_", 1)[1])
            row["rotation"][2] = ((.382*index) % 1)*360/p["count"]
        # The separate assembly has no dovetail slots. Keep an actual mating
        # cylinder instead of occupying the same material as the wheel rim.
        row["cuts"] = [_cylinder_cut(p["root_radius"], 2*length, (0, 0, -length))]
    # Keep guide tips inside the tapered wall over their axial chord.
    def outer_rail(key):
        points = groups[key]["parameters"]["profile"]
        return [(z, r) for r, z in points[:len(points)//2]]

    compressor_case = outer_rail("core_casing")
    turbine_case = outer_rail("core_casing_turbine")
    if "frame_strut_front" in groups:
        strut = groups["frame_strut_front"]
        p = strut["parameters"]
        z = strut["position"][2]
        p["root_radius"] = max(_at(compressor_case, z+u*p["root_chord"]) for u in (-.51, 0, .51)) + .005*radius
        p["tip_radius"] = min(_at(outer_rail("bypass_duct"), z+u*p["tip_chord"])
                              for u in (-.51, .51))-wall-.002*radius
    for guide in parts:
        name = guide["name"]
        if not name.startswith(("compressor_stator_", "turbine_stator_")):
            continue
        p = guide["parameters"]
        disk = groups[name.replace("_stator_", "_rotor_")+"_disk"]
        rail = compressor_case if name.startswith("compressor_") else turbine_case
        half = .53*max(p["root_chord"], p["tip_chord"])
        front = disk["position"][2] - .504*disk["parameters"]["rim_width"]
        z = min(guide["position"][2], front-half-.001*length)
        guide["position"][2] = z
        radius_limit = min(_at(rail, offset) for offset in (z-half, z, z+half))-.72*wall
        extent = .25*max(p["root_chord"], p["tip_chord"])
        limit = math.sqrt(radius_limit**2-extent**2)-.001*radius
        if limit > p["root_radius"]+.20*max(p["root_chord"],p["tip_chord"]):
            p["tip_radius"] = min(limit, p["tip_radius"])
    count = min(58, groups["fan_rotor"]["parameters"]["count"]+6)
    existing = sum(p["parameters"]["count"] if p["operation"].endswith("_row") else 1 for p in parts)
    if existing + count <= MAX_SOLIDS and len(parts) < MAX_PARTS:
        guide, _ = _seated_airfoil(.483*radius, .955*radius, .022*length, .019*length,
                                    (-35, -23), .001*length, -.025*radius, count,
                                    camber=-.058, thickness=.09)
        guide["root_radius"] = .483*radius
        parts.append({"name": "fan_stator", "operation": "airfoil_blade_row", "parameters": guide,
                      "position": [0, 0, .255*length], "rotation": [0, 0, 0], "color": [.53,.57,.61,1]})


def build_structure_concept(graph, *, image_path=None):
    """Use graph evidence for represented families/counts; disclose every geometric default.

    Image boxes are deliberately not converted to millimetres. Nominal dimensions
    establish a useful preview coordinate system when the source has no scale.
    """
    from .engine_structure import validate_structure_graph
    graph = validate_structure_graph(graph)
    if graph['engine_kind'] != 'turbofan':
        raise ValueError('Detailed structure geometry currently supports turbofan references only')
    components = graph['components']
    ledger = []
    def members(family):
        return [c for c in components if c['family'] == family and c['status'] != 'unknown']
    auxiliary_counts = {}
    def estimate_instances(family, default, maximum, minimum=1):
        groups=members(family)
        ranged=[c for c in groups if c['count_unit']=='instances' and c['count_range']]
        exact=bool(groups) and len(ranged)==len(groups) and all(
            c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
            and c['count_range'][0]==c['count_range'][1] for c in ranged)
        lower=sum(c['count_range'][0] for c in ranged)
        upper=sum(c['count_range'][1] for c in ranged) if len(ranged)==len(groups) and groups else maximum
        low=max(minimum,lower);high=min(maximum,upper)
        if low>high:
            raise ValueError(f'The specified {family} instance count cannot fit the supported {minimum}..{maximum} detail budget; it was not changed')
        estimate=(sum(round(sum(c['count_range'])/2) for c in ranged)+len(groups)-len(ranged)) if ranged else default
        used=max(low,min(high,estimate))
        auxiliary_counts[family]=used
        ledger.append({'parameter':family+'_instances','family':family,'used':used,'count_unit':'instances',
                       'source':'model-count-range' if ranged else 'procedural-concept-default',
                       'requested_estimate':estimate,'accepted_range':[low,high],
                       'range_selection':'exact bounds preserved; otherwise bounded midpoint/default',
                       'model_claims_exact_count':exact,'exactly_measured':False})
        return used
    def estimate_rows(family, default, maximum):
        groups = members(family)
        ranges = [c['count_range'] for c in groups if c['count_unit']=='axial_rows' and c['count_range']]
        value = sum(max(1,round(sum(r)/2)) for r in ranges) if ranges else default
        exact = bool(ranges) and all(c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
                                    and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1] for c in groups)
        if exact and not 1 <= value <= maximum:
            raise ValueError('An exactly specified axial row count exceeds the supported detail budget; it was not changed')
        used = max(1,min(maximum,value))
        ledger.append({'parameter':family+'_axial_rows','used':used,
                       'source':'model-visible-count-range' if ranges else 'procedural-concept-default',
                       'exactly_measured':False,'model_claims_exact_count':exact,
                       'range_selection':'midpoint; bounded for concept complexity','requested_estimate':value})
        return used
    compressor = estimate_rows('compressor_rotor',8,12)
    turbine = estimate_rows('turbine_rotor',4,6)
    fans = members('fan_rotor')
    fan_range = next((c['count_range'] for c in fans if c['count_unit']=='circumferential_blades' and c['count_range']),[])
    exact_fan=bool(fan_range) and all(c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
                                   and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1] for c in fans)
    if exact_fan and not 4 <= fan_range[0] <= 64:
        raise ValueError('An exactly specified fan count exceeds the supported detail budget; it was not changed')
    fan_count = fan_range[0] if exact_fan else (max(16,min(48,round(sum(fan_range)/2))) if fan_range else 36)
    ledger.append({'parameter':'fan_circumferential_blades','used':fan_count,
                   'source':'model-count-range-midpoint' if fan_range else 'procedural-concept-default',
                   'exactly_measured':False,'model_claims_exact_count':exact_fan})
    def circumferential_count(family,default):
        groups=[c for c in members(family) if c['count_unit']=='circumferential_blades' and c['count_range']]
        exact=[c['count_range'][0] for c in groups if c['status']=='observed' and c['count_basis'] in ['visible_complete','annotation']
               and c['count_range'][0]==c['count_range'][1]]
        if len(set(exact))>1:
            raise ValueError('Distinct annotated per-stage blade counts require explicit per-stage modeling; they were not replaced by one default')
        if exact:
            used=exact[0]
            if not 4<=used<=64:raise ValueError('Annotated circumferential blade count exceeds the supported detail budget; it was not changed')
        elif groups:
            low=max(4,max(c['count_range'][0] for c in groups));high=min(64,min(c['count_range'][1] for c in groups))
            if low>high:raise ValueError('Circumferential count ranges disagree; explicit per-stage review is required')
            used=max(low,min(high,default))
        else:used=default
        ledger.append({'parameter':family+'_circumferential_blades','used':used,'source':'model-annotated-count' if exact else
                       ('model-range-bounded-family-assumption' if groups else 'disclosed-family-design-assumption'),
                       'model_claims_exact_count':bool(exact),'exactly_measured':False})
        return used
    compressor_count=circumferential_count('compressor_rotor',36)
    turbine_count=circumferential_count('turbine_rotor',24)
    dimensions=graph['dimensions_mm']
    length, diameter=dimensions['length'],dimensions['diameter']
    scale_verified=length is not None and diameter is not None
    length=float(length or 1000)
    from .rotor_silhouette import short_cowl_proportions
    fitted_nacelle = _shows_long_nacelle(graph)
    outline = None
    if (not fitted_nacelle and graph['image_kind'] in {'rendered_cutaway', 'engineering_drawing'}
            and not any(dimensions.values())):
        outline = short_cowl_proportions(image_path, graph['intake_side'])
    diameter=float(diameter or length*(outline["diameter_length_ratio"] if outline else .5))
    if not 40 <= length <= 20000 or not 20 <= diameter <= 20000:
        raise ValueError('Preview/annotated dimensions exceed supported CAD bounds')
    ledger.append({'parameter':'overall_scale','length_mm':length,'diameter_mm':diameter,
                   'source':'model-read-dimensions-unverified' if scale_verified else 'nominal-preview-coordinate-units',
                   'exactly_measured':False})
    cowl_end = .73 if fitted_nacelle else .39
    fan_z = .143 if fitted_nacelle else .099
    # The booster is larger than the aft compressor. The hot case grows again
    # over the expanding turbine stages. Coordinates are generic proportions.
    core_curve = [( .15,.29),(.22,.42),(.30,.45),(.39,.36),(.50,.31),(.565,.365),
                  (.64,.39),(.72,.31),(.79,.355),(.86,.425),(.91,.43)]
    if outline:
        cowl_end = outline["cowl_end_fraction"]
        fan_z = .151
        neck, hot = outline["neck_radius_fraction"], outline["hot_case_radius_fraction"]
        core_curve = [(.246,.442),(.30,.472),(.39,.385),(.50,neck),(.565,neck),
                      (.64,neck+.064),(.72,hot*.84),(.79,hot*.905),(.86,hot*.98),(.91,hot)]
        ledger.append({"parameter": "projected_outline", "source": "unscaled-cutaway-silhouette",
                       "exactly_measured": False, **outline})
    exhaust = core_curve[-1][1]
    envelope = _curve([(0,.87),(.056,.99),(.121,1),(.22,.98),(.39,.84),
                       (.61,.72),(.78,.64),(.91,max(.55, exhaust+.066)),(1,.37)])
    stations = [(z, r, None) for z, r in [(0,.87),(.056,.99),(.121,1),(1,.37)]]
    stations += [(z, _at(envelope, z), r) for z, r in core_curve]
    stations.sort()
    profile={'stations':[dict(z=z,outer_radius=r,**({'core_radius':c} if c else {})) for z,r,c in stations],
             'blade_bands':{'fan':[fan_z],
                            'compressor':[.265+(.50-.265)*i/max(1,compressor-1) for i in range(compressor)],
                            'turbine':[.72+(.865-.72)*i/max(1,turbine-1) for i in range(turbine)]}}
    if outline:
        profile["short_cowl_cutaway"] = True
        profile["blade_bands"]["compressor"] = [.282+(.562-.282)*i/max(1,compressor-1)
                                                 for i in range(compressor)]
    recipe={'name':'Engine_Structure_Concept','model_kind':'turbofan','length_mm':length,'diameter_mm':diameter,
            'compressor_stages':compressor,'turbine_stages':turbine,'fan_blade_count':fan_count,
            'compressor_blade_count':compressor_count,'turbine_blade_count':turbine_count,'core_ratio':.58,
            'shaft_ratio':.035,'rear_ratio':.27,'compressor_start_fraction':.265,
            'compressor_end_fraction':.50,'turbine_start_fraction':.72,'turbine_end_fraction':.865,
            'assumptions':['Perspective image: this assembly is a disclosed structural concept, not measured reconstruction.',
                           'Unseen stage counts, circumferential counts, profiles and dimensions remain estimates.']}
    spec=compile_engine_geometry(recipe,profile)
    radius=diameter/2
    parts=spec['parts']
    def part(name,operation,parameters,position=None,color=(.46,.51,.57,1),rotation=None):
        value={'name':name,'operation':operation,'parameters':parameters,'position':position or [0,0,0],
               'rotation':rotation or [0,0,0],'color':list(color)}
        parts.append(value)
        return value
    def casing(name,curve,wall,color):
        shape=[[r*radius,z*length] for z,r in curve]
        shape += [[r*radius-wall,z*length] for z,r in reversed(curve)]
        return part(name,'revolve',{'profile':shape,'angle':360},color=color)
    cowl_landmarks = [(0,.87),(.056,.99),(.121,1),(.22,.98)]
    cowl_landmarks += ([(.41,.935),(.59,.83),(.68,.75),(cowl_end,.70)] if fitted_nacelle
                       else [(.285,.978),(.35,.965),(cowl_end,.947)] if outline
                       else [(.285,.963),(.35,.92),(cowl_end,.88)])
    cowl = _curve(cowl_landmarks, 6)
    wall = min(radius*.018, length*.006)
    parts[:] = [p for p in parts if not p['name'].startswith('outer_casing')]
    casing('outer_casing', _profile_interval(cowl, 0, .22), wall, (.30,.34,.37,1))
    exit_start = .655 if fitted_nacelle else cowl_end
    casing('bypass_duct', _profile_interval(cowl, .22, exit_start), wall, (.35,.39,.42,1))
    if fitted_nacelle:
        casing('bypass_nozzle', _profile_interval(cowl, exit_start, cowl_end), wall, (.32,.36,.39,1))
    nozzle = ([(.91,exhaust),(.938,exhaust*1.018),(.974,exhaust*.957),(1,exhaust*.847)]
              if outline else [(.91,.43),(.938,.421),(.974,.379),(1,.337)])
    casing('exhaust_casing', _curve(nozzle, 6),
           wall*.72, (.35,.37,.38,1))
    tail = next((part for part in parts if part["name"] == "outlet_centerbody"), None)
    if tail:
        start_r, start_z = tail["parameters"]["profile"][0]
        if outline:
            shaft = next(part for part in parts if part["name"] == "main_shaft")
            shaft["parameters"]["height"] = start_z - shaft["position"][2]
        start = start_z / length
        end = .993
        contour = _curve([(start,start_r/radius),(start+(end-start)*.34,start_r/radius*.93),
                          (start+(end-start)*.72,start_r/radius*.49),(end,.006)], 5)
        tail["parameters"]["profile"] = [[r*radius,z*length] for z, r in contour] + [[0,end*length],[0,start_z]]
    ledger.append({"parameter":"turbofan_installation", "used":"installed_separate_flow" if fitted_nacelle else "exposed_core",
                   "source":"cowl distribution in component evidence; generic meridional proportions",
                   "fan_plane_fraction":fan_z, "fan_cowl_end_fraction":cowl_end,
                   "core_nozzle_end_fraction":1.0, "exactly_measured":False})
    for p in parts:
        if p['name'].startswith('compressor_rotor_'):
            p['color']=[.38,.49,.57,1]
    # Add only auxiliary families actually proposed/visible in the input graph.
    if members('shaft'):
        shaft_groups=members('shaft')
        known=[c['count_range'][0] for c in shaft_groups if c['count_basis'] in ['visible_complete','annotation'] and c['status']=='observed'
               and len(c['count_range'])==2 and c['count_range'][0]==c['count_range'][1]]
        shaft_count=sum(known) if len(known)==len(shaft_groups) else 2
        if not 1 <= shaft_count <= 3:
            raise ValueError('The specified shaft count exceeds the supported 1..3 concept spools')
        if shaft_count >= 2:
            part('high_pressure_shaft','tube',{'outer_radius':radius*.065,'inner_radius':radius*.045,'height':length*.48},[0,0,length*.25],(.35,.40,.45,1))
        if shaft_count == 3:
            part('intermediate_pressure_shaft','tube',{'outer_radius':radius*.09,'inner_radius':radius*.075,'height':length*.36},[0,0,length*.29],(.40,.43,.46,1))
        ledger.append({'parameter':'shaft_topology','used':shaft_count,
                       'source':'procedural-concept','exactly_measured':False,
                       'limitation':'Spool number, independent speeds and coupling are not resolved from this image.'})
    observed_bearings = [component for component in members("bearing") if component["status"] == "observed"]
    if observed_bearings:
        support = _bearing_housings(observed_bearings, {p["name"]: p for p in parts}, part)
        ledger.append(support)
        auxiliary_counts["bearing"] = support["used"]
    if members('strut') or members('bypass_duct'):
        strut_count=estimate_instances('strut',8,16,minimum=2)
        strut_z = .289 if outline else .263
        part('frame_strut_front','airfoil_blade_row',{'root_radius':radius*(_at(core_curve,strut_z)-.006),
             'tip_radius':radius*_at(cowl,strut_z)-wall+radius*.004,
             'root_chord':length*.035,'tip_chord':length*.025,'thickness_ratio':.16,'camber_ratio':0,
             'stagger_root_deg':0,'stagger_tip_deg':0,'sweep':0,'lean':0,'count':strut_count},[0,0,length*strut_z],(.32,.36,.39,1))
    if members('flange'):
        flange_count=estimate_instances('flange',5,6)
        anchors = [.02, .205, .37, .68, .88]
        if flange_count == 1:
            locations = [anchors[1]]
        elif flange_count <= len(anchors):
            locations = [anchors[round(i*(len(anchors)-1)/(flange_count-1))] for i in range(flange_count)]
        else:
            locations = [anchors[0] + (anchors[-1]-anchors[0])*i/(flange_count-1) for i in range(flange_count)]
        casings = [p for p in parts if p["name"] in {"outer_casing", "bypass_duct", "bypass_nozzle", "exhaust_casing"}
                   or p["name"].startswith("core_casing")]
        interfaces = []
        for index, station in enumerate(locations, 1):
            z = length*station
            candidates = []
            for casing_part in casings:
                axial = [p[1] for p in casing_part["parameters"]["profile"]]
                if min(axial) < z < max(axial):
                    candidates.append(casing_part)
            casing_part = next((candidate for candidate in candidates if candidate["name"] in {"outer_casing", "bypass_duct", "bypass_nozzle"}),
                               candidates[0] if candidates else None)
            if casing_part is None:
                raise ValueError("No continuous casing surface available at a concept flange station")
            interfaces.append(_flange_interface(index, z, casing_part, length, radius, part))
        ledger.append({"parameter": "flange_interfaces", "used": len(interfaces), "source": "procedural_casing_seat",
                       "exactly_measured": False, "interfaces": interfaces})
    if members('piping'):
        pipe_count=estimate_instances('piping',4,8)
        core=core_curve
        angles=[90] if pipe_count==1 else [30+125*i/(pipe_count-1) for i in range(pipe_count)]
        for i,angle in enumerate(angles):
            a=math.radians(angle)
            name = f'external_pipe_{i+1}'
            path, cuts = [], []
            zs = [.333,.37,.45,.54,.62,.69,.78]
            tube = min(radius*(.009 if i%2 else .012), .006*length)
            for j,z in enumerate(zs):
                if j in (0,len(zs)-1):
                    case = "core_casing" if not j else "core_casing_turbine"
                    shell = next(p for p in parts if p["name"] == case)
                    top, cutter = _pipe_seat(part, shell, name+("_front" if not j else "_aft"),
                                             angle, z*length, length, radius)
                    cuts.append(cutter)
                    r, aa = top-1.2*tube, a
                else:
                    r = radius*(_at(core,z)+.13+.035*math.sin(j*math.pi/(len(zs)-1)))
                    aa = a+.035*math.sin(j*1.2)
                path.append([r*math.cos(aa),r*math.sin(aa),length*z])
            line = part(name,'pipe',{'path':path,'radius':tube},color=(.56,.59,.60,1))
            line["cuts"] = cuts
    if outline:
        _fit_cutaway_rotors(parts, length, radius)
        spec['assumptions'].insert(0, 'Projected silhouette informs nominal cowl, compressor waist and exhaust proportions. Hidden dimensions and perspective corrections remain assumptions.')
    _trim_frame(parts, radius)
    spec['assumptions']=(spec['assumptions'][:23]+[
        'Engine structure skill pipeline: image evidence groups and geometry coverage are linked separately; no matching score establishes actual hidden geometry.',
        'Fan/core profiles, stage midpoints, blade shapes, vane counts, wall thickness, fastener counts and routed pipe paths are procedural concept parameters.',
        'Image rectangles and oblique axial intervals are not measured CAD coordinates. No silhouette IoU from a previous orthographic sketch applies here.',
        'Unscaled input uses nominal interchange coordinates (L=1000); numerical millimetres are not real-world dimensions until scale is supplied.' if not scale_verified else 'Dimensions read by the model still require independent drawing verification.',
        'Illustrative coaxial shaft tubes do not certify spool connectivity, bearing support or rotor/stator clearances.',
        'Annular flange mates seat on their casing profile. Through bolts and nuts use nominal shanks. Pipe seats represent attachments, not internal passages. Thread profiles and preload are not resolved.',
        'No exact reproduction, assembly interference, performance, CFD, manufacturing or learned weight update is claimed.'])
    spec=validate_cad(spec)
    coverage=[]
    for component in components:
        prefixes=FAMILY_PREFIXES.get(component['family'],[])
        names=[p['name'] for p in spec['parts'] if any(p['name'].startswith(prefix) for prefix in prefixes)]
        count=auxiliary_counts.get(component['family'])
        single_group=len(members(component['family']))==1
        count_range=component['count_range']
        range_satisfied=(count_range[0]<=count<=count_range[1]
                         if count is not None and single_group and component['count_unit']=='instances' and count_range else None)
        coverage.append({'component_id':component['id'],'family':component['family'],
                         'evidence_status':component['status'],'geometry_groups':names,
                         'representation':'procedural-concept' if names else 'not-generated',
                         'requested_count_range':count_range,'count_unit':component['count_unit'],
                         'generated_family_instance_count':count,
                         'count_range_satisfied':range_satisfied,
                         'count_assignment_scope':'family total; individual subgroup ownership is unresolved' if not single_group else 'single recognized group',
                         'exact_reconstruction_verified':False})
    return spec,{'scale_status':'model-dimensions-unverified' if scale_verified else 'nominal-unscaled',
                 'preview_dimensions':{'length':length,'diameter':diameter},'parameter_ledger':ledger,
                 'component_coverage':coverage,'complete_reproduction_verified':False,
                 'unrepresented_visible_components':[c['component_id'] for c in coverage if c['evidence_status']=='observed' and not c['geometry_groups']],
                 'orthographic_profile_extraction_used':False,'engineering_verified':False}
