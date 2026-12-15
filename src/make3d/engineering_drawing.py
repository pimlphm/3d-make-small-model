"""Generate and cache a 1:1 CAD drawing of the current assembly or one BOM item."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

from .drawing_sheet import Sheet, label, scale_description, default_notes, _clean, _factor, num

_lock = RLock()
REV = "drawing-2"


def _options(options, receipt, group):
    fields = {"title": label(group,receipt), "material": "待核定", "notes":default_notes(receipt,group)}
    if not isinstance(options,dict) or set(options)-fields.keys():
        raise ValueError("图签字段无效")
    fields.update(options)
    if not isinstance(fields["notes"],list) or len(fields["notes"])!=4:
        raise ValueError("请输入四条技术要求")
    def valid(v,n):
        if not isinstance(v,str) or len(v)>n or not _clean(v):
            raise ValueError(f"字段不能为空且不能超过 {n} 个字符")
        return _clean(v)
    return {"title":valid(fields["title"],96), "material":valid(fields["material"],32),
            "notes":[valid(v,66) for v in fields["notes"]]}


def _titleblock(s, options, receipt, code, section, group, qty):
    s.box(9,9,411,288)
    s.line(9,271,411,271,"FRAME")
    s.text(15,279.5,options["title"],6.1,fit=192)
    s.text(219,279.5,"轴向断面" if section else "正投影视图",4.2)
    s.text(260,279.5,"零件图" if group else "总图",4.2)
    s.text(316,279.5,"设计草图    /    未审定，禁止直接投产",4.1,"VERIFY",fit=89)
    s.line(9,62,411,62,"FRAME")
    s.line(245,9,245,62,"FRAME")
    s.text(15,55.5,"加工与检验要求",4.2)
    s.text(131,55.5,scale_description(receipt),3.5,"VERIFY",fit=108)
    for i,line in enumerate(options["notes"]):
        y=45.8-9.8*i
        s.text(15,y,str(i+1).zfill(2),3.2,"TABLE")
        s.text(26,y,line,3.65,fit=211)
    for y in (21,33,45):
        s.line(245,y,411,y)
    def row(y,cells):
        x=245
        for w,val in cells:
            if x!=245:s.line(x,y-6,x,y+6)
            s.text(x+w/2,y,val,3.55,center=True,fit=w-5)
            x+=w
    s.text(328,53.5,options["title"],5,center=True,fit=156)
    row(39,[(24,"图号"),(66,code),(25,"数量"),(51,str(qty))])
    row(27,[(24,"材料"),(66,options["material"]),(25,"投影"),(51,"第一角法")])
    scale = "1 ∶ "+num(s.f) if s.f>=1 else num(1/s.f)+" ∶ 1"
    row(15,[(24,"比例"),(38,scale),(19,"单位"),(20,"mm"),(25,"图幅"),(40,"A3  /  模型 1∶1")])


def _table(s,heading,headers,rows):
    x0=259
    x1=402
    y=150
    count=len(rows)
    dy=min(11,73/(1+count))
    edges=(x0,316,360,x1)
    s.text(x0,y+7,heading,4.,fit=140)
    s.box(x0,y-dy*(count+1),x1,y,"TABLE")
    for x in edges[1:3]:
        s.line(x,y-dy*(count+1),x,y)
    for j,row in enumerate([headers]+rows):
        if j:s.line(x0,y,x1,y)
        for a,b,t in zip(edges,edges[1:],row):
            s.text((a+b)/2,y-dy*.5,t,min(3.6,dy*.57),center=True,fit=b-a-4)
        y-=dy


def _schedule(s,receipt,group,groups,spans,stations,part):
    p=(part or {}).get("parameters",{})
    machine=receipt.get("machine") or {}
    profile=machine.get("radial_profile")
    if profile and group!="impeller_blades":
        values=machine["dimensions_mm"]
        rows=[]
        if not group or machine["family"]!="radial_impeller":
            if profile["repeat_count"]:
                rows.append(("齿数" if machine["family"]=="spur_gear" else "叶片数","Z",str(profile["repeat_count"])))
            if machine["family"]=="radial_impeller":
                rows.append(("根尖偏转角","°",num(profile["sweep_deg"])))
            rows.append(("外径","D",num(values["outer_diameter"])))
        if profile.get("bolt_holes_px"):
            rows.append(("均布孔数","n",str(len(profile["bolt_holes_px"]))))
        for k,key,sym in [("hub_diameter","轮毂直径","d1"),("bore_diameter","内孔直径","d"),
                       ("root_diameter","齿根圆直径","df"),("bolt_circle_diameter","孔分布圆直径","PCD"),
                       ("bolt_diameter","通孔直径","d2"),("keyway_width","键槽宽","b"),
                       ("keyway_depth","键槽深","t")]:
            if values.get(k):rows.append((key,sym,num(values[k])))
        rows.append(("轴向厚度（估）","B",num(spans[2])))
        _table(s,"正视轮廓    /    尺寸核对",("项目","代号","数值"),rows)
    elif "centerline_deg" in p:
        rows=[(str(i+1),num(ctr),num(w)) for i,(ctr,w) in enumerate(zip(p["centerline_deg"],p["sector_width_deg"]))]
        _table(s,"叶根至叶尖    /    径向等分",("站位","中心角 (°)","角宽 (°)"),rows)
    elif stations:
        rows=[(str(r["index"]).zfill(2)+"   /   "+num(r["start_mm"]),
               num(r["end_mm"]-r["start_mm"]),num(r["diameter_mm"])) for r in stations]
        if len(rows)>11: rows=rows[:10]+[("共 "+str(len(stations))+" 段","其余见","轴段清单")]
        _table(s,"轴段尺寸    /    从左端起算",("序号   /   起点","段长","直径"),rows)
    elif "root_chord" in p and "tip_chord" in p:
        rows=[]
        if part["operation"]=="airfoil_blade_row":
            p={**p,"mid_chord":(p["root_chord"]+p["tip_chord"])/2,
               "stagger_mid_deg":(p["stagger_root_deg"]+p["stagger_tip_deg"])/2}
        for k,desc in [("root","叶根"),("mid","叶中"),("tip","叶尖")]:
            rows.append((desc,num(p[k+"_chord"]) if k+"_chord" in p else "—",
                         num(p["stagger_"+k+"_deg"]) if "stagger_"+k+"_deg" in p else "—"))
        _table(s,"叶型参数    /    以三维曲面为准",("截面","弦长","安装角 (°)"),rows)
    elif group or len(groups)==1:
        rows=[("轴向长度","L",num(spans[2])),("横向包络","X",num(spans[0])),("纵向包络","Y",num(spans[1]))]
        for k,desc,symbol,mul in [("radius","外径","D",2),("outer_radius","外径","D",2),
                       ("inner_radius","内径","d",2),("bore_radius","内孔","d",2),
                       ("tip_radius","叶尖半径","R",1),("root_radius","叶根半径","r",1),
                       ("count","阵列数","N",1),("teeth","齿数","Z",1)]:
            if isinstance(p.get(k),(float,int)):
                rows.append((desc,symbol,num(p[k]*mul)))
        _table(s,"尺寸核对",("项目","代号","数值"),rows)
    else:
        rows=[(label(k,receipt),str(len(items)),num(sum(i.get("volume_mm3",0) for i in items)/1000))
              for k,items in groups.items()]
        if len(rows)>8:
            rows=rows[:7]+[("另 "+str(len(groups)-7)+" 类","见零件清单","—")]
        _table(s,"装配明细    /    共 "+str(sum(map(len,groups.values())))+" 件",("名称","件数","总体积 (cm³)"),rows)


def make_sheet(receipt, views, groups, group, options, code, folder):
    lower,upper=views["bounds_mm"]
    spans=[hi-lo for hi,lo in zip(upper,lower)]
    dx,dy,dz=spans
    f=_factor(max(dz/198,dy/66,dx/66,1e-6))
    s=Sheet(f)
    section=bool(views.get("section"))
    _titleblock(s, options, receipt, code, section, group, len(groups[group]) if group else 1)
    front=views["section"] if section else views["front"]
    top=views["top"]
    end=views["end"]
    cx,cy,cz=[(a+b)/2 for a,b in zip(lower,upper)]
    def front_xy(z,y):return 131+(z-cz)/f,224+(y-cy)/f
    def top_xy(z,x):return 131+(z-cz)/f,121+(x-cx)/f
    def end_xy(x,y):return 329+(x+cx)/f,224+(y-cy)/f
    parts=receipt["spec"]["parts"]
    part=next((p for p in parts if p["name"]==group),parts[0] if len(parts)==1 else None)
    machine=receipt.get("machine") or {}
    stations=machine.get("stations",[]) if not group else []
    if not stations or not all(k in stations[0] for k in ("index","start_mm","end_mm","diameter_mm")):
        stations=[]
    axis=lower[0]<0<upper[0] and lower[1]<0<upper[1] and not receipt.get("hand_profile")
    s.view(front,front_xy,(None,0) if axis else None)
    s.view(top,top_xy,(None,0) if axis else None)
    s.view(end,end_xy,(0,0) if axis else None)
    if views.get("right") and dz/f<38:
        s.view(views["right"],lambda u,v:(61+(u-cx)/f,224+(v-cy)/f),(0,0))
        s.text(61,175,"右视图    /    原图方向",3.7,"TABLE",center=True)
    # Locate witness lines at the measured bounds of each view, including
    # section extents when the cutting plane misses a feature.
    a,b,c,d=front["bounds"]
    left,low=front_xy(a,b)
    right,high=front_xy(c,d)
    s.dim((left,high),(right,high),high+9)
    is_round=bool(stations or (part and part["operation"] in {"tube","cylinder","aero_disk"}))
    s.dim((left,low),(left,high),left-11,vertical=True,diameter=is_round and not section)
    a,b,c,d=top["bounds"]
    x,y=top_xy(a,b)
    s.dim((x,y),top_xy(a,d),x-11,vertical=True)
    profile=machine.get("radial_profile")
    if profile and group!="impeller_blades" and profile.get("bolt_holes_px"):
        dims=machine["dimensions_mm"]
        k=dims["outer_diameter"]/2/profile["radius_px"]
        r=dims["bolt_circle_diameter"]/2
        s.circle(*end_xy(0,0),r/f,"CENTER")
        for u,v,rh in profile["bolt_holes_px"]:
            x,y=end_xy(-u*k,v*k)
            h=rh*k/f+1.8
            s.line(x-h,y,x+h,y,"CENTER")
            s.line(x,y-h,x,y+h,"CENTER")
        s.dim(end_xy(-r,0),end_xy(r,0),224+dy/(2*f)+8,diameter=True)
    if part and part["operation"] in {"airfoil_blade_row","profiled_blade_row"} and (right-left)<84:
        # Spanwise design sections used for the loft, in the local blade frame.
        from .blade_geometry import _section_coordinates
        geom=part["parameters"]
        simple=part["operation"]=="airfoil_blade_row"
        for i,(fraction,tag) in enumerate([(0.,"叶根"),(.5 if simple else .52,"叶中"),(1.,"叶尖")]):
            r=geom["root_radius"]+fraction*(geom["tip_radius"]-geom["root_radius"])
            if simple:
                from .cad import airfoil_section_coordinates
                upper,lower=airfoil_section_coordinates(geom,fraction)
                outline=upper+lower
            else:
                upper,lower,te,_,_=_section_coordinates(geom,fraction,r)
                outline=upper+[te]+lower
            xx=[p[2] for p in outline]
            yy=[p[0] for p in outline]
            if max(max(xx)-min(xx),max(yy)-min(yy))/f>52:continue
            x=207-(min(xx)+max(xx))/(2*f)
            y=239-i*65-(min(yy)+max(yy))/(2*f)
            s.path([(x+p[2]/f,y+p[0]/f) for p in outline],"OUTLINE")
            s.text(207,210-i*65,tag+"  "+str(int(100*fraction))+"%  /  设计截面",3,"TABLE",center=True)
    circles=sorted({r for u,v,r in end["circles"] if abs(u)+abs(v)<1e-4 and r/f>2})
    if profile and group!="impeller_blades":
        dims=machine["dimensions_mm"]
        circles=[dims[k]/2 for k in ("bore_diameter","hub_diameter" if group=="main_shaft" else "outer_diameter") if dims.get(k)]
    for i,r in enumerate(circles[:1]+([circles[-1]] if len(circles)>1 else [])):
        s.dim(end_xy(0,-r),end_xy(0,r),329+dx/(2*f)+10+i*12,vertical=True,diameter=True)
    if stations:
        last=-100
        for r in stations:
            u,v=r["start_mm"],r["end_mm"]
            x1,y1=front_xy(u,-r["diameter_mm"]/2)
            x2,_=front_xy(v,0)
            if x2-x1>=11 and x1>=last:
                s.dim((x1,y1),(x2,y1),low-9)
                last=x2-.1
    s.text(131,175,"轴向断面    X = "+num(front.get("plane_x_mm",0))+" mm" if section else "主视图",
           3.7,"TABLE",center=True)
    s.text(131,72,"俯视图",3.7,"TABLE",center=True)
    s.text(329,175,"左视图",3.7,"TABLE",center=True)
    _schedule(s,receipt,group,groups,spans,stations,part)
    return s.save(folder)


def drawing(receipt, folder, *, group=None, section=False, options=None):
    from .drawing_views import DrawingProjector
    if not isinstance(section,bool) or (group is not None and not isinstance(group,str)):
        raise ValueError("请选择有效视图和部件")
    raw=Path(receipt["files"]["bom"]).read_bytes()
    groups=defaultdict(list)
    for item in json.loads(raw)["parts"]:
        groups[item["group"]].append(item)
    if group is not None and group not in groups:
        raise ValueError("未在当前装配中找到该零件")
    defaults=_options({},receipt,group)
    fields=_options(options if options is not None else {},receipt,group)
    fingerprint=sha256(raw).hexdigest().upper()[:8]
    number=list(groups).index(group)+1 if group else 0
    code=f"{fingerprint}-{number:03d}"+("-S" if section else "")
    revision="radial-3" if (receipt.get("machine") or {}).get("radial_profile") else "blade-3" if group and "blade" in group else REV
    key=sha256(json.dumps([revision,code,fields,scale_description(receipt)],sort_keys=True).encode()).hexdigest()[:20]
    output=Path(folder)/"drawings"/key
    index=output/"sheet.json"
    with _lock:
        if index.is_file() and (output/"sheet.dxf").is_file() and (output/"sheet.svg").is_file():
            return json.loads(index.read_bytes()),output
        node=groups[group][0]["name"] if group else None
        views=DrawingProjector(receipt).project(node,section=section)
        if section and not views.get("section"):
            raise ValueError("该零件在所选平面上无有效断面，请查看三视图")
        meta=make_sheet(receipt,views,groups,group,fields,code,output)
        meta.update(code=code,options=fields,defaults=defaults,section=section,group=group,
                    node=node,method=views["method"],basis=scale_description(receipt),
                    parts=[dict(group=k,label=label(k,receipt),qty=len(v)) for k,v in groups.items()])
        index.write_text(json.dumps(meta,ensure_ascii=False,allow_nan=False),encoding="utf8")
        return meta,output
