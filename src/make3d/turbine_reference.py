"""Ground-based axial gas turbine inferred from a reference view, in mm."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .cad import export_cad, validate_cad
from .rotating_machines import (
    MACHINE_FAMILIES, _Layout, _bores, _complete, _cylinder_cut,
    _jacket, _parameter_basis, _seated_airfoil, _seated_strut, template_recipe, validate_machine_recipe,
)

_FAMILY = "industrial_gas_turbine"
_SHELL = [.22,.59,.57,.42]
_FIXED = [.36,.64,.66,1]
_ROTOR = [.54,.67,.75,1]
_COLD = [.25,.58,.72,1]
_HOT = [.87,.65,.32,1]
_SKID = [.32,.46,.56,1]


def _turn(a, key, title, section, z, color, rotating=False):
    a.add(key, title, "revolve", {"profile": section, "angle": 360}, z, color, rotating=rotating)


def _stages(a, n, compressor):
    """Meridional taper per module, alternating moving and fixed aerofoil rows."""
    start, stop, r0, r1 = (.20,.585,.82,.63) if compressor else (.762,.90,.80,1.)
    r, shaft, l = a.radius, a.shaft, a.length
    prefix, title = ("compressor", "压气机") if compressor else ("power_turbine", "动力涡轮")
    pitch = l*(stop-start)/n
    for i in range(n):
        name = f"{prefix}_{i+1:02d}"
        label = f"{title}第{i+1}级"
        z = start*l + i*pitch
        f = i/max(1, n-1)
        # A cylindrical seat in the tapered casing supplies positive area at each vane tip.
        fore = (r0+(r1-r0)*i/n)*r
        aft = (r0+(r1-r0)*(i+1)/n)*r
        bore = min(fore, aft) - .043*r
        _turn(a, name+"_case", label+"静叶机匣",
              [[bore,0],[fore,0],[aft,pitch],[bore,pitch]], z, _SHELL)
        root = r*(.34+.075*f if compressor else .495-.095*f)
        tip = bore-.025*r
        rotor_z = z + (.26 if compressor else .74)*pitch
        stator_z = z + (.75 if compressor else .25)*pitch
        width = min(.36*pitch, .123*r)
        half = .58*width
        shoulder = shaft + .42*(root-shaft)
        edge = [[shaft,-half],[shoulder,-half],[.8*root+.2*shaft,-.56*half],
                [.9*root+.1*shaft,-.56*half],[.96*root+.04*shaft,-half],[root,-half]]
        _turn(a, name+"_disk", label+"轮盘", edge+[[x,-y] for x,y in reversed(edge)], rotor_z, _ROTOR, True)
        count = 18+round(12*f) if compressor else 24-round(6*f)
        sign = 1 if compressor else -1
        chord = width/math.cos(math.radians(37))
        blade, trim = _seated_airfoil(root, tip, chord, 1.06*chord,
            (37*sign, sign*(60 if compressor else 53)), .04*width, .10*(tip-root)*sign,
            count, camber=sign*(.07 if compressor else .115), thickness=.098 if compressor else .125)
        a.add(name+"_rotor_blade", label+"动叶", "airfoil_blade_row", blade, rotor_z,
              _COLD if compressor else _HOT, rotating=True, cuts=trim, rotation=(0,0,i*.31*360/count))
        vane, _ = _seated_airfoil(root+.03*r, bore, .96*width, .85*width,
            (-32*sign,-21*sign),0,0,count+3,camber=-.085*sign,thickness=.105)
        vane.update(root_radius=root+.03*r, tip_radius=bore+.014*r)
        a.add(name+"_stator_vane",label+"导叶","airfoil_blade_row",vane,stator_z,_FIXED,
              cuts=[_jacket(bore,r*1.2,2*width,-width)])
    a.clearance[prefix+"_nominal_tip_gap"] = .025*r


def _ends(a):
    l,r,s = a.length,a.radius,a.shaft
    a.drive_shaft()
    # The load shaft projects upstream beyond the intake lip.
    a.tube("output_flange","输出轴联接法兰",s+.103*r,s,0,.017*l,_ROTOR,rotating=True,
           cuts=[_bores(s+.056*r,.015*r,-.002*l,.022*l)])
    a.tube("output_step","输出轴肩",s+.038*r,s,.017*l,.037*l,_ROTOR,rotating=True)
    _turn(a,"inlet_lip","进气喇叭口",[[.97*r,0],[1.025*r,0],[1.025*r,.006*l],
          [r,.006*l],[.82*r,.060*l],[.777*r,.060*l]],.08*l,_SHELL)
    for side, label, z, end, radius in (("front","前",.14,.20,.82*r),("rear","后",.90,1.,r)):
        bore = radius-.043*r
        a.tube(side+"_bearing_casing",label+"支承机匣",radius,bore,z*l,(end-z)*l,_SHELL)
        start,height = (z+.012)*l,.033*l
        seat = a.bearing(side,start,height)
        a.tube(side+"_bearing_housing",label+"轴承座",seat+.031*r,seat,start,height,_FIXED)
        for j in range(4):
            _seated_strut(a, f"{side}_strut_{j+1}", f"{label}承力支板 {j+1}",seat+.031*r,
                          bore,.041*r,j*math.pi/2,start,height)
        a.tube(side+"_frame_ring",label+"承力环",radius+.06*r,radius,start,height,_FIXED)
        # Semi-saddles face-seat on the frame and bear directly on the bed.
        depth = 1.53*r
        a.add(side+"_mount",label+"鞍形支座","box",{"size":[1.25*r, depth-.48*r,height]},
              start+height/2,_FIXED,y=-(depth+.48*r)/2,
              cuts=[_cylinder_cut(radius+.06*r,2*height,(0,(depth+.48*r)/2,-height))])
    a.add("support_bed","底座","box",{"size":[1.79*r,.114*r,.875*l]},.540*l,_SKID,y=-1.587*r)
    a.tube("exhaust_flange","排气接合法兰",1.06*r,r,.984*l,.016*l,_FIXED,
           cuts=[_bores(1.034*r,.012*r,-.003*l,.024*l,16)])


def _burner(a):
    r,l,s = a.radius,a.length,a.shaft
    _turn(a,"combustor_casing","燃烧室机匣",[[.587*r,0],[.63*r,0],[r,.032*l],[r,.148*l],
          [.80*r,.177*l],[.757*r,.177*l],[.957*r,.148*l],[.957*r,.032*l]],.585*l,_SHELL)
    a.tube("combustor_dome","环形燃烧室头部",.957*r,.455*r,.626*l,.012*l,_HOT,
           cuts=[_bores(.683*r,.104*r,-.002*l,.016*l,12)])
    for side,title,ratio,end in (("outer","外",.87,.72),("inner","内",.49,.55)):
        _turn(a,"combustor_"+side+"_liner",f"环形火焰筒{title}衬",
              [[ratio*r,0],[ratio*r,.073*l],[end*r,.116*l],[(end-.021)*r,.116*l],
               [(ratio-.021)*r,.073*l],[(ratio-.021)*r,0]],.638*l,_HOT)
    a.tube("combustor_support_flange","燃烧室前法兰",1.084*r,r,.623*l,.015*l,_FIXED)
    a.tube("combustor_rear_flange","燃烧室后法兰",1.05*r,r,.711*l,.015*l,_FIXED)
    # The collector and delivery pipes are outside-envelope solids, not flow domains.
    a.add("fuel_feed_pipes","燃料支管","cylinder_row",
          {"count":12,"orbit_radius":1.049*r,"radius":.013*r,"height":.046*l},
          .577*l,_FIXED)
    _turn(a,"fuel_manifold","环形燃料总管",[[1.031*r,0],[1.067*r,0],
          [1.077*r,-.004*l],[1.077*r,-.010*l],[1.067*r,-.014*l],
          [1.031*r,-.014*l],[1.021*r,-.010*l],[1.021*r,-.004*l]],.577*l,_FIXED)
    a.tube("rotor_spacer","燃烧段轴套",s+.069*r,s,.585*l,.177*l,_ROTOR,rotating=True)

def compile_turbine_reference(*, ratio=None, compressor_stages=None, turbine_stages=None, recipe=None):
    source = validate_machine_recipe(recipe if recipe is not None else template_recipe(_FAMILY))
    if source["family"] != _FAMILY:
        raise ValueError("参考视图机型必须为工业燃气轮机")
    dimensions, counts = _complete(source)
    basis = {"dimensions_mm": _parameter_basis(source["dimensions_mm"], dimensions),
             "counts": _parameter_basis(source["counts"], counts)}
    if (source["dimensions_mm"]["length"] is None and isinstance(ratio,(float,int))
            and 1.8<=ratio<=7 and ratio*dimensions["outer_diameter"]<=20000):
        dimensions["length"] = round(ratio*dimensions["outer_diameter"],3)
        basis["dimensions_mm"]["length"] = "estimated-aspect-ratio"
    for key,n,limit,nominal in (("compressor_stages", compressor_stages,12,10),
                                ("turbine_stages",turbine_stages,6,3)):
        if source["counts"][key] is None:
            if type(n) is int and 1<=n<=limit:
                counts[key] = n
                basis["counts"][key] = "estimated-visible-rows"
            else:
                counts[key] = nominal
    a = _Layout(dimensions)
    _ends(a)
    _stages(a, counts["compressor_stages"], True)
    _burner(a)
    _stages(a, counts["turbine_stages"], False)
    assumptions = [
        "图像补全的单轴工业燃气轮机概念装配。尺寸、级数来源见参数记录，未标定的比例与叶型不可用于制造。",
        "主轴沿 Z 轴，轴伸位于进气端。两轴承按径向简支处理，滚子不并入轴系惯量。",
        "燃料总管与支管为外形包络，未求解内部流道。鞍座和底座为支承布置假设。",
        "实体接触与间隙只验证几何装配，未验证热膨胀、强度及气动性能。"]
    spec = validate_cad(dict(name=source["name"],units="mm",assumptions=assumptions,parts=a.parts))
    report = dict(schema_version=1, family=_FAMILY, family_label=MACHINE_FAMILIES[_FAMILY],
                  dimensions_mm=dimensions, counts=counts, components=a.components,
                  parameter_basis=basis, observations=source["observations"], assumptions=assumptions,
                  clearance_mm=a.clearance, engineering_design_verified=False,
                  reference_view="industrial_cutaway")
    if not any(source["dimensions_mm"].values()):
        report["scale_status"] = "nominal-unscaled"
    return spec,report

def _check_assembly(parts, report, spec):
    """Transfer only distances invariant under the exact coaxial array transform.

    The root/seat contact partition verifies each row's transformations. An
    asymmetric opposite body, including any drilled shell, always forces a
    separate distance calculation. Bearings remain nominal roller contacts.
    """
    from .rotating_machines import _bounds
    from .solid_connections import verify_connections
    from .load_path import catalog_routes
    roles = {c["id"]:c["role"] for c in report["components"]}
    rollers = {c["id"]:c["rolling_between"][0] for c in report["components"] if "rolling_between" in c}
    if len(parts)!=sum(c["count"] for c in report["components"]) or len(parts)!=len({p.name for p in parts}):
        raise ValueError("燃气轮机装配零部件清单不一致")
    stationary, rotating = [], []
    for p in parts:
        (rotating if roles[p.group]=="rotating" else stationary).append((p,_bounds(p.shape)))
    joints = verify_connections(parts,report["components"])
    joints["load_paths"] = catalog_routes(parts,report,joints)
    if len(joints["load_paths"])!=2:
        raise ValueError("工业燃机前后支承未全部连接至底座支架")
    axial = {p["name"] for p in spec["parts"] if p["operation"] in ("tube","cylinder","revolve")
             and p["parameters"].get("angle",360)==360 and p["position"][:2]==[0,0]
             and p["rotation"][:2]==[0,0] and not p.get("cuts")}
    def key(a,b):
        return a.group if a.operation=="airfoil_blade_row" and b.group in axial else a.name
    checked = set()
    closest = None
    reused = rolling = 0
    tol = 1e-5
    for rotor,rb in rotating:
        for fixed,sb in stationary:
            if any(h+tol<u or v+tol<l for (l,h),(u,v) in zip(rb,sb)):
                continue
            if rollers.get(fixed.group)==rotor.group:
                rolling += 1
                continue
            pair = key(rotor,fixed), key(fixed,rotor)
            if pair in checked:
                reused += 1
                continue
            checked.add(pair)
            gap = rotor.shape.distance(fixed.shape)
            if not math.isfinite(gap) or gap<=tol:
                raise ValueError(f"燃气轮机转静件接触 {rotor.name} / {fixed.name}")
            if closest is None or gap<closest[0]:
                closest = gap,rotor.name,fixed.name
    return dict(rotating_solids=len(rotating), stationary_solids=len(stationary),
                bounds_rejected_pairs=len(rotating)*len(stationary)-len(checked)-reused-rolling,
                exact_brep_pairs_checked=len(checked), coaxial_pattern_pairs=reused,
                intentional_roller_pairs=rolling, connections=joints,
                minimum_exact_clearance_mm=closest[0] if closest else None,
                minimum_exact_clearance_pair=list(closest[1:]) if closest else None,
                scope="B-rep distances for overlapping bounds. Reuse only for axisymmetric counterparts of verified rigid blade arrays.")

def reference_preview(spec,out):
    """Temporary low-resolution row mesh; downstream tools use only final OCC solids."""
    import numpy as np
    import trimesh
    from .assembly_preview import _solid
    scene = trimesh.Scene()
    for part in spec["parts"]:
        p = part["parameters"]
        if part["operation"] == "box":
            mesh = trimesh.creation.box(p["size"])
        elif part["operation"] == "extrude":
            # All extrusions here are straight radial support prisms.
            mesh = trimesh.convex.convex_hull(np.array([[x,y,z] for z in (0,p["height"])
                                                       for x,y in p["polygon"]]))
        else:
            obj = part
            if part["operation"] == "airfoil_blade_row" and part["cuts"][0]["operation"] == "tube":
                # Project the profiled vane tips to the carrier bore.
                bore = part["cuts"][0]["parameters"]["inner_radius"]
                rail = [[bore,-p["root_chord"]],[bore,p["root_chord"]],[2*bore,1],[2*bore,-1]]
                obj = {**part,"cuts":[{"operation":"revolve","parameters":{"profile":rail}}]}
            verts,faces = _solid(obj)
            mesh = trimesh.Trimesh(verts,faces,process=False)
            if mesh.volume<0:
                mesh.invert()
        if part["rotation"][2]:
            mesh.apply_transform(trimesh.transformations.rotation_matrix(
                math.radians(part["rotation"][2]), [0,0,1]))
        mesh.apply_translation(part["position"])
        mesh.apply_scale(.001)
        mesh.visual.face_colors = np.asarray(part["color"])*255
        scene.add_geometry(mesh,node_name=part["name"],geom_name=part["name"])
    path = Path(out)/"industrial-preview.glb"
    path.write_bytes(scene.export(file_type="glb"))
    return path


def build_turbine_reference(image_path, out, *, ratio=None, compressor_stages=None, turbine_stages=None,
                            features=(), progress=None, on_preview=None, recipe=None):
    from .sketch import prepare_image
    out = Path(out).resolve()
    out.mkdir(parents=True,exist_ok=True)
    notify = progress or (lambda msg:None)
    spec,report = compile_turbine_reference(ratio=ratio, compressor_stages=compressor_stages,
                                          turbine_stages=turbine_stages, recipe=recipe)
    observations = list(features or report["observations"])
    report["observations"] = observations
    counts = report["counts"]
    notify(f"按工业燃气轮机展开压气机 {counts['compressor_stages']} 级、涡轮 {counts['turbine_stages']} 级")
    if on_preview:
        try:
            path = reference_preview(spec,out)
        except (ValueError, IndexError, RuntimeError, ArithmeticError, OSError):
            pass
        else:
            on_preview({"files":{"glb":str(path)}, "spec":spec, "machine":report, "preview_type":"assembly"})
    notify("校核转静间隙、轴承与底座连接，导出独立实体")
    files = export_cad(spec,out/"model",part_steps=True,
                       parts_validator=lambda parts:_check_assembly(parts,report,spec))
    geometry = json.loads(Path(files["report"]).read_bytes())["assembly_geometry"]
    report.update(geometry_verification=geometry,load_paths=geometry["connections"]["load_paths"])
    record = dict(recipe=recipe or template_recipe(_FAMILY), image_aspect_ratio=ratio,
                  compiler="industrial_cutaway", counts=counts,
                  dimensions_mm=report["dimensions_mm"], parameter_basis=report["parameter_basis"])
    for key, data in (("machine_recipe",record),("machine_report",report)):
        target = out/(key.replace("_","-")+".json")
        target.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
        files[key] = str(target)
    return dict(workflow="rotating_machine", spec=spec, machine=report, files=files,
                input=str(image_path), image=prepare_image(image_path)[1],
                concept_only=True, weights_updated=False,
                metrics=dict(source="industrial-cutaway", observed_features=observations, estimated_dimensions=True,
                             interpretation="按轴流工业燃气轮机构型补全。叶排、轴向比例和不可见细节为概念估计，详见参数来源。"))
