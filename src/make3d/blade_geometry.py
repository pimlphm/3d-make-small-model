"""Smooth illustrative aero blades and mechanically connected conceptual blisks.

Coordinates: Z is the shaft/axial direction; span initially points along +Y.
Stagger is the metal chord angle FROM +Z towards +X, not a velocity angle.
The v1 construction uses planar loft sections, a sufficiently buried root cap,
and an exact cylindrical tip trim. It does not claim recovered engine airfoils.
"""
from __future__ import annotations
import math

FAMILIES = ("fan", "compressor", "turbine")
BLADE_FIELDS = {
    "family": {"type": "string", "enum": list(FAMILIES)},
    **{key: {"type": "number", "minimum": .01, "maximum": 20000}
       for key in ("root_radius", "tip_radius", "root_chord", "mid_chord", "tip_chord", "root_embed")},
    **{key: {"type": "number", "minimum": .025, "maximum": .3}
       for key in ("thickness_root_ratio", "thickness_tip_ratio")},
    **{key: {"type": "number", "minimum": -.20, "maximum": .20}
       for key in ("camber_root_ratio", "camber_tip_ratio")},
    **{key: {"type": "number", "minimum": -80, "maximum": 80}
       for key in ("stagger_root_deg", "stagger_mid_deg", "stagger_tip_deg")},
    **{key: {"type": "number", "minimum": -20000, "maximum": 20000}
       for key in ("sweep", "lean")},
}
BLISK_FIELDS = {
    **BLADE_FIELDS,
    "count": {"type": "integer", "minimum": 2, "maximum": 64},
    **{key: {"type": "number", "minimum": .01, "maximum": 20000}
       for key in ("bore_radius", "web_thickness", "rim_width", "hub_thickness", "rim_radial_depth")},
    "root_fillet": {"type": "number", "minimum": 0, "maximum": 100},
}


def measure_volume(shape):
    """Integrate trimmed spline solids with explicit accuracy evidence.

    Fixed-order OCCT mass quadrature can differ substantially after STEP has
    standardized a periodic spline, despite an unchanged solid boundary. Split
    integration at B-spline spans and require successive Gauss--Kronrod estimates
    to stabilize. These are numerical mass checks, not design certification.
    """
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    if not shape.Solids():
        return {"method":"adaptive_gauss_kronrod_bspline_spans","volume_mm3":0.,
                "estimated_relative_error":0.,"successive_relative_change":0.,
                "relative_change_limit":5e-7,"estimates":[]}
    estimates=[]
    for eps in (1e-7,1e-9,1e-11):
        properties=GProp_GProps()
        error=BRepGProp.VolumePropertiesGK_s(shape.wrapped,properties,
                    Eps=eps,OnlyClosed=True,IsUseSpan=True)
        volume=properties.Mass()
        if not math.isfinite(error) or error<0 or not math.isfinite(volume) or volume<=0:
            raise ValueError("Adaptive solid-volume integration failed")
        estimates.append({"requested_relative_tolerance":eps,"volume_mm3":volume,
                          "estimated_relative_error":error})
        # A tightly fitted cylindrical blade-seat trim can leave a difficult
        # spline span. Refine once more only when the first pair disagrees.
        if len(estimates)>=2:
            change=abs(estimates[-1]["volume_mm3"]-estimates[-2]["volume_mm3"])/volume
            if change<=5e-7 and error<=1e-7:
                break
    else:
        raise ValueError("Solid-volume integration did not converge within the required numerical tolerance")
    return {"method":"adaptive_gauss_kronrod_bspline_spans","volume_mm3":volume,
            "estimated_relative_error":error,"successive_relative_change":change,
            "relative_change_limit":5e-7,"estimates":estimates}


def validate_geometry(p, blisk=False):
    """Geometry relationships additional to the CAD schema's scalar bounds."""
    if p["family"] not in FAMILIES or p["tip_radius"] <= p["root_radius"]:
        raise ValueError("A profiled blade needs a supported family and a positive radial span")
    span = p["tip_radius"] - p["root_radius"]
    if max(p[k] for k in ("root_chord", "mid_chord", "tip_chord")) > span * 4:
        raise ValueError("Profiled blade chord exceeds the bounded four-span concept budget")
    if p["root_embed"] >= p["root_radius"] * .8:
        raise ValueError("Requested root_embed must be smaller than 80% of root radius")
    if blisk:
        if not 0 < p["bore_radius"] < p["root_radius"] - p["rim_radial_depth"]:
            raise ValueError("Blisk bore must lie inside the rim's inner radius")
        if not p["web_thickness"] <= min(p["rim_width"], p["hub_thickness"]):
            raise ValueError("The disk web cannot exceed the rim or bore-hub thickness")


def _smooth(t):
    t = max(0., min(1., t))
    return t*t*(3-2*t)


def _three(t, a, b, c):
    """C1 three-control law, with an explicit midspan design station."""
    return a+(b-a)*_smooth(t/.52) if t <= .52 else b+(c-b)*_smooth((t-.52)/.48)


def section_values(p, t):
    """Public span schedule used in reports and deterministic construction."""
    u = max(0., min(1., t))
    family = p["family"]
    # A fan has a broader outer sweep; the turbine uses a more restrained stack.
    sweep_power = {"fan": 2.6, "compressor": 1.7, "turbine": 1.3}[family]
    chord = _three(u, p["root_chord"], p["mid_chord"], p["tip_chord"])
    thickness = p["thickness_root_ratio"] + (p["thickness_tip_ratio"]-p["thickness_root_ratio"])*_smooth(u)
    camber = p["camber_root_ratio"] + (p["camber_tip_ratio"]-p["camber_root_ratio"])*_smooth(u)
    # Buried attachment is thicker and blends into the airfoil over 8% span.
    neck_factor = 1 + .65 * (1-_smooth(max(0., t)/.08))
    if t < 0:
        neck_factor = 1.65
    return {"t": t, "chord": chord, "thickness_ratio": thickness*neck_factor,
            "camber_ratio": camber,
            "stagger_deg": _three(u, p["stagger_root_deg"], p["stagger_mid_deg"], p["stagger_tip_deg"]),
            "sweep": p["sweep"]*(.12*u+.88*u**sweep_power),
            "lean": p["lean"]*_smooth(u),
            "stacking_fraction": {"fan": .38, "compressor": .40, "turbine": .43}[family]}


def _section_coordinates(p, t, radius, samples=32):
    """Two analytic airfoil sides and a finite rounded trailing-edge midpoint."""
    v = section_values(p, t)
    angle = math.radians(v["stagger_deg"])
    ca, sa = math.cos(angle), math.sin(angle)
    chord, m, tr = v["chord"], v["camber_ratio"], v["thickness_ratio"]
    trailing_half = chord * {"fan": .002, "compressor": .0025, "turbine": .004}[p["family"]]
    def transform(axial, tangent):
        return (tangent*ca+axial*sa+v["lean"], radius,
                axial*ca-tangent*sa+v["sweep"])
    def point(u, side):
        yc = 4*m*u*(1-u)
        theta = math.atan(4*m*(1-2*u))
        # Closed-TE NACA-like thickness plus a declared finite TE allowance.
        yt = 5*tr*(.2969*math.sqrt(u)-.126*u-.3516*u*u+.2843*u**3-.1036*u**4)
        yt += trailing_half/chord*u
        axial = (u-v["stacking_fraction"]-side*yt*math.sin(theta))*chord
        tangent = (yc+side*yt*math.cos(theta))*chord
        return transform(axial,tangent)
    stations = [.5-.5*math.cos(math.pi*i/samples) for i in range(samples+1)]
    upper = [point(u,1) for u in stations]
    lower = [point(u,-1) for u in reversed(stations)]
    te_mid = transform((1-v["stacking_fraction"])*chord+trailing_half,0)
    # Consistent endpoint tangents join both skins smoothly around the nose.
    theta_le = math.atan(4*m)
    normal_axial, normal_tangent = -math.sin(theta_le), math.cos(theta_le)
    nose_tangent = (normal_tangent*ca+normal_axial*sa,0,normal_axial*ca-normal_tangent*sa)
    chord_tangent = (sa,0,ca)
    return upper,lower,te_mid,nose_tangent,chord_tangent


def attachment_metrics(p):
    """Minimum planar embedding that buries the WHOLE root cap within the rim."""
    validate_geometry(p)
    upper,lower,te,_,_ = _section_coordinates(p,-.01,p["root_radius"])
    x_max=max(abs(v[0]) for v in upper+lower+[te])+p["root_chord"]*.005
    radial_margin=max(.15,p["root_radius"]*.006)
    available=p["root_radius"]-radial_margin
    if x_max >= available:
        raise ValueError("Planar root is too wide for this rim radius; increase hub radius or use a cylindrical-section design")
    y_limit=math.sqrt(available*available-x_max*x_max)
    effective=max(p["root_embed"],p["root_radius"]-y_limit)
    root_y=p["root_radius"]-effective
    upper,lower,_,_,_=_section_coordinates(p,-effective/(p["tip_radius"]-p["root_radius"]),root_y)
    radii=[math.hypot(x,y) for x,y,z in upper+lower]
    zvalues=[z for x,y,z in upper+lower]
    axial_margin=p["root_chord"]*.01
    return {"root_embed_requested_mm":p["root_embed"],"root_embed_effective_mm":effective,
            "root_cap_radius_max_mm":max(radii),"root_cap_radius_min_mm":min(radii),
            "root_cap_buried_clearance_mm":p["root_radius"]-max(radii),
            "root_cap_axial_min_mm":min(zvalues)-axial_margin,"root_cap_axial_max_mm":max(zvalues)+axial_margin,
            "root_axial_extent_mm":max(zvalues)-min(zvalues)+2*axial_margin,
            "coordinate_construction":"planar radial loft, fully buried root, exact cylindrical tip trim",
            "stagger_convention":"metal chord angle from axial +Z towards tangential +X",
            "section_schedule":[section_values(p,t) for t in (0,.14,.30,.5,.7,.86,1)],
            "root_neck_thickness_multiplier":1.65,
            "span_mm":p["tip_radius"]-p["root_radius"]}


def surface_complexity(shape):
    """NURBS representation size, an audit of loft parameterization complexity."""
    from OCP.BRep import BRep_Tool
    records=[]
    for face in shape.Faces():
        surface=BRep_Tool.Surface_s(face.wrapped)
        if hasattr(surface,'NbUPoles'):
            records.append({"u_poles":surface.NbUPoles(),"v_poles":surface.NbVPoles(),
                            "u_knots":surface.NbUKnots(),"v_knots":surface.NbVKnots(),
                            "u_degree":surface.UDegree(),"v_degree":surface.VDegree()})
    return {"face_count":len(shape.Faces()),"bspline_surfaces":records,
            "max_u_poles":max([r['u_poles'] for r in records] or [0]),
            "max_v_poles":max([r['v_poles'] for r in records] or [0])}


def _wire(cq,p,t,radius):
    upper,lower,te_mid,nose,along=_section_coordinates(p,t,radius)
    te=cq.Edge.makeThreePointArc(cq.Vector(*upper[-1]),cq.Vector(*te_mid),cq.Vector(*lower[0]))
    # One periodic C2 edge avoids independently parameterized upper/TE/lower
    # seam edges. The same periodic interpolation goes around LE and finite TE.
    points=[cq.Vector(*v) for v in upper]
    points.extend(te.positionAt(f) for f in (.2,.4,.6,.8))
    points.extend(cq.Vector(*v) for v in lower[:-1])
    parameters=[i/len(points) for i in range(len(points)+1)]
    return cq.Wire.assembleEdges([cq.Edge.makeSpline(points,periodic=True,parameters=parameters,tol=1e-7)])


def build_profiled_blade(p):
    """Return one valid smooth blade with a buried root and cylindrical tip."""
    import cadquery as cq
    metrics=attachment_metrics(p)
    span=metrics["span_mm"]
    t0=-metrics["root_embed_effective_mm"]/span
    stations=[t0,0,.14,.30,.50,.70,.86,1,1.025]
    wires=[_wire(cq,p,t,p["root_radius"]+span*t) for t in stations]
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    builder=BRepOffsetAPI_ThruSections(True,False)
    builder.SetMaxDegree(3)
    builder.CheckCompatibility(False)
    for wire in wires:
        builder.AddWire(wire.wrapped)
    builder.Build()
    solid=cq.Solid(builder.Shape())
    if not solid.isValid() or len(solid.Solids())!=1:
        raise ValueError("Cubic spanwise loft is invalid before cylindrical tip trimming")
    # Intersection with an exact cylinder gives a curved, constant-radius tip.
    bb=solid.BoundingBox()
    clip=cq.Solid.makeCylinder(p["tip_radius"],bb.zlen+20,cq.Vector(0,0,bb.zmin-10))
    solid=solid.intersect(clip).clean()
    if not solid.isValid() or len(solid.Solids())!=1 or solid.Volume()<=0:
        raise ValueError("Profiled blade did not produce one valid positive-volume solid")
    return solid.Solids()[0]


def absolute_tessellation(shape,tolerance=.06,angular_tolerance=.15):
    """Mesh with an absolute millimetre deflection, unlike CQ's relative default."""
    from OCP.BRepTools import BRepTools
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    BRepTools.Clean_s(shape.wrapped)
    BRepMesh_IncrementalMesh(shape.wrapped,tolerance,False,angular_tolerance,False)
    return shape.tessellate(tolerance,angular_tolerance)


def build_disk(p):
    """A smooth dished forged-disk concept with bore boss, web and axial rim."""
    import cadquery as cq
    validate_geometry(p,blisk=True)
    metrics=attachment_metrics(p)
    minimum_width=2*max(abs(metrics["root_cap_axial_min_mm"]),abs(metrics["root_cap_axial_max_mm"]))+2*p["root_fillet"]+.1
    if p["rim_width"] < minimum_width:
        raise ValueError(f"rim_width must be at least {minimum_width:.3f} mm to cover this root axial envelope and fillet")
    if p["rim_radial_depth"] < p["root_radius"]-metrics["root_cap_radius_min_mm"]+.1:
        raise ValueError("rim_radial_depth does not contain the fully embedded blade root")
    bore,radius=p["bore_radius"],p["root_radius"]
    ri=radius-p["rim_radial_depth"]
    boss=min(ri*.70,max(bore*1.5,(bore+ri)*.34))
    if boss <= bore:
        raise ValueError("Insufficient radial space between bore boss and blade rim")
    web_start=boss+(ri-boss)*.32
    rim_start=boss+(ri-boss)*.74
    anchors=[(bore,p["hub_thickness"]*.5),(boss,p["hub_thickness"]*.5),
             (web_start,p["web_thickness"]*.5),(rim_start,p["web_thickness"]*.5),
             (ri,p["rim_width"]*.5),(radius,p["rim_width"]*.5)]
    points=[]
    for i,(a,b) in enumerate(zip(anchors,anchors[1:])):
        for j in range(6):
            if i and j==0:continue
            t=j/5
            points.append(cq.Vector(a[0]+(b[0]-a[0])*t,0,a[1]+(b[1]-a[1])*_smooth(t)))
    upper=cq.Edge.makeSpline(points)
    lower=cq.Edge.makeSpline([cq.Vector(v.x,0,-v.z) for v in reversed(points)])
    outer=cq.Edge.makeLine(points[-1],cq.Vector(points[-1].x,0,-points[-1].z))
    inner=cq.Edge.makeLine(cq.Vector(points[0].x,0,-points[0].z),points[0])
    wire=cq.Wire.assembleEdges([upper,outer,lower,inner])
    disk=cq.Workplane('XZ').newObject([wire]).toPending().revolve(360,(0,0),(0,1)).val()
    if not disk.isValid() or len(disk.Solids())!=1 or disk.Volume()<=0:
        raise ValueError("Dished disk failed its positive solid checks")
    return disk


def build_aero_blisk(p,with_metrics=False):
    """Fuse the actual blade bodies to the disk and optionally blend root edges."""
    validate_geometry(p,blisk=True)
    blade=build_profiled_blade(p)
    disk=build_disk(p)
    attachment=inspect_attachment(p,blade=blade,disk=disk)
    overlap=attachment["single_blade_disk_common_volume_mm3"]
    if overlap <= max(1e-5,blade.Volume()*1e-5):
        raise ValueError("Blade and disk have no meaningful root-volume overlap")
    if attachment["external_blade_passage_clear"] is not True:
        raise ValueError("Adjacent blade bodies overlap outside the disk; a single fused solid would conceal a closed passage")
    if p["root_fillet"]>0 and p["root_fillet"]*5 >= attachment["root_region_neighbor_gap_mm"]:
        raise ValueError("Requested root fillet is too large for the local inter-blade passage; reduce it or revise the blade layout")
    blades=[blade.rotate((0,0,0),(0,0,1),360*i/p["count"]) for i in range(p["count"])]
    body=disk.fuse(*blades).clean()
    if not body.isValid() or len(body.Solids())!=1:
        raise ValueError("Blade-disk union is disconnected or invalid")
    root_edges=[]
    if p["root_fillet"]>0:
        radius=p["root_radius"]
        for edge in body.Edges():
            radii=[math.hypot(v.x,v.y) for v in [edge.positionAt(t) for t in (0,.25,.5,.75,1)]]
            if max(abs(r-radius) for r in radii)<max(1e-3,radius*1e-5) and edge.Length()<math.pi*radius:
                root_edges.append(edge)
        if not root_edges:
            raise ValueError("No root-cylinder junction edges available for the requested blend")
        body=body.fillet(p["root_fillet"],root_edges).clean()
        if not body.isValid() or len(body.Solids())!=1:
            raise ValueError("Requested blade-root fillet produced an invalid/disconnected solid")
    # Return the actual fused solid rather than its one-child boolean compound.
    body=body.Solids()[0]
    mass=measure_volume(body) if with_metrics else None
    metrics={**attachment,"blade_family":p["family"],"blade_count":p["count"],
             "blade_volume_mm3":attachment["single_blade_volume_mm3"],
             "disk_volume_mm3":attachment["disk_volume_mm3"],
             "single_blade_disk_common_volume_mm3":overlap,"fused_solid_count":len(body.Solids()),
             "root_fillet_mm":p["root_fillet"],"filleted_root_edge_count":len(root_edges),
             "valid":body.isValid(),
             **({"fused_volume_mm3":mass["volume_mm3"],"volume_integration":mass} if mass else {}),
             "section_count":9,"section_curve":"one C2 periodic B-spline around pressure/suction skins and rounded finite trailing edge",
             "scope":"independently authored geometric rotor concept; not calibrated aerodynamic/attachment/manufacturing design"}
    return (body,metrics) if with_metrics else body


def inspect_attachment(p,*,blade=None,disk=None):
    """Actual solid intersection, separate from aerodynamic/manufacturing claims."""
    blade=build_profiled_blade(p) if blade is None else blade
    disk=build_disk(p) if disk is None else disk
    blade_mass=measure_volume(blade)
    disk_mass=measure_volume(disk)
    common_mass=measure_volume(blade.intersect(disk))
    overlap=common_mass["volume_mm3"]
    passage={"external_blade_passage_clear":None,"external_neighbor_overlap_mm3":None,
             "external_neighbor_gap_mm":None,"root_region_neighbor_gap_mm":None}
    if isinstance(p.get("count"),int) and p["count"]>=2:
        import cadquery as cq
        exposed=blade.cut(disk).clean()
        neighbor=exposed.rotate((0,0,0),(0,0,1),360/p["count"])
        intersection=measure_volume(exposed.intersect(neighbor))["volume_mm3"]
        gap=exposed.distance(neighbor)
        bb=exposed.BoundingBox()
        root_zone=cq.Solid.makeCylinder(p["root_radius"]+(p["tip_radius"]-p["root_radius"])*.14,
                                       bb.zlen+20,cq.Vector(0,0,bb.zmin-10))
        root_piece=exposed.intersect(root_zone)
        root_neighbor=root_piece.rotate((0,0,0),(0,0,1),360/p["count"])
        root_gap=root_piece.distance(root_neighbor)
        passage={"external_blade_passage_clear":intersection<=max(1e-7,blade_mass["volume_mm3"]*1e-9) and gap>1e-4,
                 "external_neighbor_overlap_mm3":intersection,"external_neighbor_gap_mm":gap,
                 "root_region_neighbor_gap_mm":root_gap,
                 "passage_scope":"actual unfilleted blade solids after subtracting the disk; not aerodynamic throat or manufacturing tolerance certification"}
    return {**attachment_metrics(p),**passage,"single_blade_volume_mm3":blade_mass["volume_mm3"],
            "blade_surface_complexity":surface_complexity(blade),
            "disk_volume_mm3":disk_mass["volume_mm3"],"single_blade_disk_common_volume_mm3":overlap,
            "attachment_volume_integration":{"blade":blade_mass,"disk":disk_mass,"common":common_mass},
            "positive_volume_attachment":overlap>max(1e-5,blade_mass["volume_mm3"]*1e-5),
            "blade_valid":blade.isValid(),"disk_valid":disk.isValid(),
            "attachment_details_restored":False}
