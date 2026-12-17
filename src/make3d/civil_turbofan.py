"""Generic civil two-spool demonstrator. All dimensions and quantities are illustrative.

Each physical instance has a B-rep and keeps its assembly location. Design numbers
are local identifiers based on geometry, not manufacturer or interchangeability data.
"""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

from .cad import ARRAY_OPERATIONS, validate_cad, _export_validated
from .rotating_machines import _bores, _cylinder_cut, _jacket, _seated_airfoil

FAMILY = "civil_turbofan"
TITLE = "民用双转子涡扇发动机"
STEEL = [.49, .57, .65, 1]
DARK = [.22, .30, .38, 1]
CASE = [.53, .61, .69, .43]
HOT = [.63, .44, .29, 1]
FASTENER = [.75, .77, .79, 1]
FAN = [.64, .72, .79, 1]
LP, HP = "main_shaft", "high_pressure_shaft"


def _design_key(part):
    """Issue a local code from the source recipe before conversion to floating point."""
    params = dict(part["parameters"])
    cuts = part.get("cuts", [])
    if part["operation"] in ARRAY_OPERATIONS:
        params.pop("count")
        if "orbit_radius" in params:
            orbit = params.pop("orbit_radius")
            cuts = [{**c, "position": [c["position"][0]-orbit, *c["position"][1:]]} for c in cuts]
    key = json.dumps([part["operation"], params, cuts], sort_keys=True, separators=(",", ":"))
    return "CT-" + hashlib.sha256(key.encode()).hexdigest()[:12].upper()


def civil_layout():
    parts, components, details = [], [], {}
    def add(key, name, op, params, z, color=STEEL, shaft=None, cuts=None, angle=0, x=0, y=0, kind="structure"):
        p = dict(name=key, operation=op, parameters=params, position=[x,y,z],
                 rotation=[0,0,angle], color=color)
        if cuts:
            p["cuts"] = cuts
        qty = params["count"] if op in ARRAY_OPERATIONS else 1
        if key in details:
            raise ValueError(key)
        parts.append(p)
        info = dict(module=module, part_no=_design_key(p), title=name, kind=kind, spool=shaft)
        components.append(dict(id=key, label=name, role="rotating" if shaft else "stationary",
                               qty=qty, **info))
        details[key] = info

    def ring(key, title, ri, ro, start, end, color=STEEL, shaft=None, **kw):
        add(key,title,"tube",dict(inner_radius=ri,outer_radius=ro,height=end-start),start,color,shaft,**kw)

    def turn(key, title, profile, color=STEEL, shaft=None):
        add(key,title,"revolve",dict(profile=[list(p) for p in profile],angle=360),0,color,shaft)

    def pattern(key,title,radius,orbit,count,z,h,color,inner=0,kind="structure"):
        cuts=[_cylinder_cut(inner, h+2, (orbit,0,-1))] if inner else None
        add(key,title,"cylinder_row",dict(radius=radius,orbit_radius=orbit,count=count,height=h),
            z,color,cuts=cuts,kind=kind)

    def joint(key,title,seat,z,n,r=5):
        # Matching pairs of drilled flanges, two bearing washers, hex head and nut.
        orbit = seat+3.4*r
        for side, name, h in (("fore","前法兰",-2*r), ("aft","后法兰",0)):
            ring(key+"_"+side,title+name,seat,seat+6*r,z+h,z+h+2*r,STEEL,
                 cuts=[_bores(orbit,r*1.08,-1,2*r+2,n)])
        pattern(key+"_head_washer",title+"头下垫圈",2*r,orbit,n,z+2*r,.4*r,
                FASTENER,r*1.05,"fastener")
        pattern(key+"_nut_washer",title+"螺母垫圈",2*r,orbit,n,z-2.4*r,.4*r,
                FASTENER,r*1.05,"fastener")
        row=dict(radius=r, orbit_radius=orbit,count=n)
        add(key+"_bolts",title+"贯穿螺栓","bolt_row",dict(row,grip=4.8*r),z+2.4*r,FASTENER,kind="fastener")
        add(key+"_nuts",title+"锁紧螺母","nut_row",row,z-2.4*r,DARK,kind="fastener")

    def vanes(key,title,ri,ro,n,z,chord,angle=27,color=STEEL,kind="vane"):
        param=dict(root_radius=ri,tip_radius=ro+4,root_chord=chord,tip_chord=.92*chord,
                   thickness_ratio=.105,camber_ratio=-.049,stagger_root_deg=-angle,
                   stagger_tip_deg=-.64*angle,sweep=chord*.045,lean=0,count=n)
        cuts=[_jacket(ro,ro+chord+20,3*chord,-1.5*chord)]
        if kind == "frame":
            param["root_radius"]=ri-3
            cuts.append(_cylinder_cut(ri, 3*chord, (0,0,-1.5*chord)))
        add(key,title,"airfoil_blade_row",param,z,color,cuts=cuts,kind=kind)

    def bearing(key,title,shaft,z,outer):
        base = 62 if shaft==LP else 94
        orbit, roller = base+19, 8
        ring(key+"_bearing_inner_race",title+"轴承内圈",base,orbit-roller,z-18,z+18,STEEL,shaft,kind="bearing")
        ring(key+"_bearing_outer_race",title+"轴承外圈",orbit+roller,base+38,z-18,z+18,STEEL,kind="bearing")
        pattern(key+"_rollers",title+"圆柱滚子",roller,orbit,20 if shaft==LP else 28,z-12,24,FASTENER,kind="bearing")
        for end, face, a in (("front","前",-16),("rear","后",12)):
            ring(key+"_cage_"+end,title+face+"保持架侧环",orbit-6,orbit+6,z+a,z+a+4,HOT,kind="bearing")
            b = z-21 if a<0 else z+18
            ring(key+"_seal_"+end,title+face+"挡油环",base+5,base+38,b,b+3,DARK,kind="seal")
        ring(key+"_support",title+"轴承座",base+38,outer,z-22,z+22,DARK,kind="bearing")

    def stage(key,title,shaft,start,pitch,ri,ro,n,hot,flange):
        base = 62 if shaft==LP else 94
        z = start+pitch*(.72 if hot else .28)
        guide = start+pitch*(.27 if hot else .73)
        c = min(.34*pitch, .72*math.tau*ri/n)
        hub,half = base+30,.25*pitch
        ring(key+"_case",title+"机匣段",ro,ro+13,start,start+pitch,CASE)
        if flange:
            joint(key+"_joint",title,ro+13,start,24,4)
        turn(key+"_disk",title+"轮盘",[(base,z-half),(hub,z-half),(hub+10,z-half*.46),
            (ri-23,z-half*.29),(ri-14,z-half*.88),(ri,z-half*.88),(ri,z+half*.88),
            (ri-14,z+half*.88),(ri-23,z+half*.29),(hub+10,z+half*.46),(hub,z+half),(base,z+half)],
            HOT if hot else STEEL,shaft)
        params,cut=_seated_airfoil(ri,ro-5,c,.9*c,(35,16),c*.06,1,n,
                                   camber=.078 if hot else .054,thickness=.12 if hot else .096)
        add(key+"_rotor",title+"动叶","airfoil_blade_row",params,z,HOT if hot else FAN,shaft,cut,
            angle=45/n,kind="blade")
        vanes(key+"_stator",title+"静叶",ri+6,ro,n+4,guide,.92*c,29,HOT if hot else STEEL)
        b = start if hot else z+half
        e = z-half if hot else start+pitch
        ring(key+"_spacer",title+"轴向隔套",base,base+17,b,e,DARK,shaft)
        ring(key+"_seal",title+"级间封严环",base+17,base+24,b+(e-b)*.35,b+(e-b)*.65,STEEL,shaft,kind="seal")

    module="01 进气与风扇"
    add(LP,"低压空心轴","tube",dict(outer_radius=62,inner_radius=44,height=3620),360,DARK,LP)
    add("high_pressure_shaft","高压空心轴","tube",dict(outer_radius=94,inner_radius=79,height=1730),1220,STEEL,HP)
    turn("inlet_lip","进气唇口",[(1095,220),(1070,106),(1076,65),(1090,38),(1110,30),(1130,38),
                               (1144,62),(1157,118),(1160,220)],FAN)
    ring("fan_front_case","风扇前机匣",1095,1160,220,665,CASE)
    ring("fan_rear_case","外涵道机匣",1095,1160,665,1150,CASE)
    joint("fan_case_joint","风扇机匣",1160,665,44,7)
    turn("inlet_spinner","进气整流锥",[(4,65),(38,79),(119,150),(233,274),(298,360),
                                   (283,360),(221,280),(109,158),(30,89),(4,82)],STEEL,LP)
    turn("fan_disk","风扇轮盘",[(62,360),(298,360),(328,399),(328,645),(270,645),
                              (244,556),(116,525),(100,630),(62,630)],DARK,LP)
    params,cut=_seated_airfoil(328,1087,192,265,(26,57),65,24,20,camber=.075,thickness=.084)
    add("fan_rotor","宽弦风扇动叶","airfoil_blade_row",params,511,FAN,LP,cut,kind="blade")
    vanes("fan_bearing_strut","风扇后承力支板",207,1095,9,687,22,0,DARK,"frame")
    vanes("bypass_guide","外涵出口导向叶片",495,1095,40,919,132,28)
    turn("bypass_exit","外涵喷口",[(1095,1150),(1160,1150),(1152,1240),(1085,1510),(1073,1510)],STEEL)
    turn("splitter","内外涵分流环",[(430,701),(475,755),(475,780),(455,780),(455,754)],STEEL)
    ring("splitter_backing","分流环支承套",468,495,780,1140,STEEL)
    ring("fan_bearing_hub","风扇轴承支承筒",144,207,677,733,DARK)
    bearing("fan_front","低压前",LP,705,144)
    module="02 增压级"
    for i in range(3):
        stage(f"booster_{i+1:02d}",f"增压第{i+1}级",LP,780+120*i,120,232+14*i,455,34+4*i,False,False)
    module="03 中介机匣与支承"
    turn("intermediate_case","中介机匣",[(455,1140),(495,1140),(416,1310),(384,1310)],CASE)
    bearing("hp_front","高压前",HP,1260,183)
    ring("front_frame_hub","中介机匣内环",183,235,1236,1282,DARK)
    # The outer ends of these struts terminate on a machined cylindrical seat.
    turn("front_frame_seat","前支板座圈",[(371,1250),(455-71*110/170,1250),(384,1310),(371,1310)],DARK)
    vanes("front_strut","中介机匣承力支板",235,371,10,1262,15,0,DARK,"frame")
    module="04 高压压气机"
    for i in range(9):
        stage(f"hpc_{i+1:02d}",f"高压压气机第{i+1}级",HP,1310+100*i,100,248+8*i,384,44+4*i,False,i>0)
    module="05 燃烧室"
    ring("combustion_case","燃烧室外机匣",384,397,2210,2650,CASE)
    joint("diffuser_joint","扩压段",397,2210,32,5)
    turn("diffuser","环形扩压器",[(254,2250),(259,2250),(254,2310),(248,2310)],STEEL)
    ring("combustion_dome","火焰筒头部端板",243,365,2310,2324,HOT,
         cuts=[_bores(308,21,-1,16,24)])
    ring("combustion_inner_liner","内火焰筒",243,251,2324,2610,HOT)
    ring("combustion_outer_liner","外火焰筒",357,365,2324,2610,HOT)
    ring("combustion_support","火焰筒外支承环",365,384,2310,2324,DARK)
    ring("combustion_tail","火焰筒尾部支承环",365,384,2590,2610,STEEL)
    pattern("dome_bushing","头部衬套",21,308,24,2297,37,DARK,16)
    pattern("swirler","旋流器套筒",16,308,24,2299,42,HOT,10)
    pattern("injector","喷嘴芯管",10,308,24,2269,59,STEEL,4)
    pattern("injector_lip","喷嘴定位环",15,308,24,2289,8,FAN,10)
    for i in range(5):
        ring("liner_band_"+str(i+1),f"火焰筒第{i+1}道加强带",365,371,2350+50*i,2358+50*i,STEEL)
    module="06 高压涡轮"
    for i in range(2):
        stage(f"hpt_{i+1:02d}",f"高压涡轮第{i+1}级",HP,2650+i*130,130,269-10*i,384,66-4*i,True,True)
    module="07 涡轮中间框架"
    bearing("hp_rear","高压后",HP,2930,188)
    ring("inter_turbine_hub","涡轮中介内环",188,222,2910,3000,DARK)
    ring("inter_turbine_shell","涡轮中介外环",384,397,2910,3000,CASE)
    vanes("inter_turbine_strut","涡轮中介支板",222,384,12,2960,42,0,STEEL,"frame")
    turn("rear_expansion","涡轮过渡机匣",[(384,3000),(397,3000),(517,3060),(504,3060)],STEEL)
    module="08 低压涡轮"
    for i in range(5):
        stage(f"lpt_{i+1:02d}",f"低压涡轮第{i+1}级",LP,3060+i*160,160,257-6*i,504,57+4*i,True,i>0)
    module="09 后支承与排气"
    bearing("lp_rear","低压后",LP,3930,157)
    ring("exhaust_inner","排气内支承环",157,217,3860,4010,DARK)
    ring("exhaust_outer","排气外支承环",504,517,3860,4010,CASE)
    vanes("rear_struts","排气承力支板",217,504,14,3930,70,0,STEEL,"frame")
    joint("exhaust_joint","排气机匣",517,3860,28,5)
    turn("outlet_centerbody","排气尾锥",[(217,4010),(134,4310),(40,4500),(26,4500),(122,4310),(201,4010)],DARK)
    turn("nozzle","核心机喷口",[(504,4010),(517,4010),(525,4165),(485,4380),(476,4380),(511,4165)],STEEL)
    module="10 附件与外部管路"
    # Flange-supported envelopes. Accessory interiors are not resolved.
    for i,(title,z,x,rad) in enumerate([("滑油过滤器",1560,514,36),("滑油泵",1860,514,39),
                                          ("起动机",2060,514,52),("发电机",2420,514,69)]):
        k=f"accessory_{i+1}"
        add(k+"_bracket",title+"支架","box",dict(size=[x-rad-397+6,38,35]),z,DARK,
            x=(397+x-rad)/2,cuts=[_cylinder_cut(397,50,(-(397+x-rad)/2,0,-25)),
                                   _cylinder_cut(rad,50,((x+rad-397)/2,0,-25))])
        add(k+"_body",title+"壳体","tube",dict(outer_radius=rad,inner_radius=rad-6,height=120),z-60,STEEL,x=x)
        for j,face in enumerate(("前","后")):
            add(k+"_cap_"+str(j),title+face+"端盖","cylinder",dict(radius=rad,height=9),z-69+129*j,DARK,x=x)
        add(k+"_stub",title+"接管","tube",dict(outer_radius=11,inner_radius=7,height=19),z+69,HOT,x=x)
    # Pipe between adjacent accessory covers.
    for i,(a,b) in enumerate([(1648,1791),(1948,1991),(2148,2351)]):
        ring("accessory_line_"+str(i+1),f"附件第{i+1}段连接管",7,10,a,b,HOT,x=514)
    sections=[]
    chunk=[]
    qty=0
    def flush():
        sections.append(validate_cad(dict(name=f"CT_{len(sections)+1:02d}",units="mm",
                                          assumptions=[],parts=list(chunk))))
    for obj, info in zip(parts,components):
        if qty+info["qty"]>800 or len(chunk)>=96:
            flush()
            chunk=[]
            qty=0
        qty+=info["qty"]
        chunk.append(obj)
    flush()
    spec=dict(name=FAMILY,units="mm",assumptions=["通用民用双转子概念样机。尺寸与件数为示例，附件仅建外形和接管。"],
              parts=[p for s in sections for p in s["parts"]])
    return spec,sections,components,details


_KIT_SHA256 = "18d728d1ac4aa23ebfb4f65dad6e6809dfbc9e5496da792d337ed4beca65e53d"


def _example_files(spec, out, progress):
    """Load a known checked example, or return None to rebuild the current recipe."""
    from zipfile import ZipFile
    from .cad import _sha
    filename = "civil-turbofan.zip"
    for base in (Path(__file__).resolve().parents[3], Path.cwd()):
        archive=base/"examples"/filename
        if archive.is_file() and _sha(archive)==_KIT_SHA256:
            break
    else:
        return None
    names=dict(model_json="model.json",step="model.step",glb="model.glb",stl="model.stl",
               bom="bom.json",report="validation.json",parts_zip="parts-step.zip")
    with ZipFile(archive) as kit:
        if json.loads(kit.read("model.json")) != spec:
            return None
        report=json.loads(kit.read("validation.json"))
        if not report["step_roundtrip_verified"] or report["model_name"]!=FAMILY:
            return None
        dest=out/"model"/("civil_turbofan-"+report["spec_sha256"][:16]+"-parts")
        dest.mkdir(exist_ok=True,parents=True)
        if progress:
            progress("载入已校验的整机与单件 STEP")
        for name in names.values():
            path=dest/name
            digest=hashlib.sha256()
            with kit.open(name) as source, path.open("wb") as target:
                while chunk := source.read(4*1024*1024):
                    digest.update(chunk)
                    target.write(chunk)
            if name!="validation.json" and digest.hexdigest()!=report["sha256"][name]:
                raise ValueError("示例实体文件校验失败")
        return {k:str(dest/name) for k,name in names.items()}


def build_civil_turbofan(out, *, progress=None):
    out=Path(out).resolve()
    spec, sections, components, details=civil_layout()
    files=_example_files(spec,out,progress)
    if files is None:
        files=_export_validated(spec,out/"model",part_steps=True,sections=sections,details=details,progress=progress)
    totals=Counter()
    for c in components:
        totals[c["module"]]+=c["qty"]
    machine=dict(family=FAMILY,family_label=TITLE,components=components,scale_status="concept",
                 module_counts=dict(totals),physical_count=sum(totals.values()),
                 design_count=len({c["part_no"] for c in components}),
                 engineering_design_verified=False,limitations=spec["assumptions"])
    from .civil_paths import verified_civil_routes
    machine["load_paths"] = verified_civil_routes()
    receipt=out/"sketch-receipt.json"
    result=dict(status="complete",workflow="rotating_machine",machine=machine,spec=spec,files=files,
                receipt=str(receipt),concept_only=True,weights_updated=False,
                metrics=dict(source="reference-template",observed_features=[],interpretation=spec["assumptions"][0]))
    receipt.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding="utf8")
    return result
