"""Generate and cache a 1:1 CAD drawing of the current assembly or one BOM item."""
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

from .drawing_sheet import Sheet, label, scale_description, default_notes, _clean, _factor, num

from .drafting import (
    SECTION_SUFFIXES, cutting_plane, deviations, limits, review, section_orientation,
    section_suffix, title_block, verify_layout,
)

_lock = RLock()
REV = "drawing-6-gb-b"


def _options(options, receipt, group):
    fields = {"title": label(group,receipt), "material": "待核定", "notes":default_notes(receipt,group),
              "organization":"3D Maker","designer":"","date":"","revision":"A","deviations":{}}
    if not isinstance(options,dict) or set(options)-fields.keys():
        raise ValueError("图签字段无效")
    fields.update(options)
    if not isinstance(fields["notes"],list) or len(fields["notes"])!=4:
        raise ValueError("请输入四条技术要求")
    def valid(v,n):
        if not isinstance(v,str) or len(v)>n or not _clean(v):
            raise ValueError(f"字段不能为空且不能超过 {n} 个字符")
        return _clean(v)
    from datetime import date
    entered = fields["date"]
    if entered:
        try:
            if date.fromisoformat(entered).isoformat()!=entered:
                raise ValueError
        except (ValueError,TypeError):
            raise ValueError("制图日期须为有效年月日") from None
    return {"title":valid(fields["title"],96), "material":valid(fields["material"],32),
            "notes":[valid(v,66) for v in fields["notes"]],
            "designer":valid(fields["designer"],12) if fields["designer"] else "",
            "date":entered or "", "revision":valid(fields["revision"],8),
            "organization":valid(fields["organization"],30),
            "deviations":deviations(fields["deviations"])}


def _titleblock(s, options, receipt, code, section, group, qty, node, *, section_mode=None, orientation=None):
    fields = {"organization":"3D Maker","designer":"","date":"","revision":"A",**options}
    title_block(s,fields,code,section,group,qty,node,scale_description(receipt),
                section_mode=section_mode,orientation=orientation)


def _table(s,heading,headers,rows):
    s.table_features = []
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
        for col,(a,b,t) in enumerate(zip(edges,edges[1:],row)):
            s.text((a+b)/2,y-dy*.5,t,min(3.6,dy*.57),center=True,fit=b-a-4)
            # A blade section or hex dimension can exist only in the parameter
            # table. Address the cell itself. Do not duplicate projection extents,
            # nor treat an assembly array count as a single-part dimension.
            if not j or col == 0:
                continue
            if headers[0] in {"截面","站位"}:
                name = (row[0] if headers[0]=="截面" else "站位 "+row[0]+" ")+headers[col].split()[0]
                unit = "°" if "°" in headers[col] else "mm"
            elif headers[0]=="项目" and col==2:
                name = row[0]
                if name in {"轴向长度","横向包络","纵向包络","Z 向包络","阵列数","均布孔数",
                            "齿数","叶片数","轴向厚度（估）"}:
                    continue
                unit = "°" if row[1]=="°" else "mm"
                if any(name==anchor["label"] and num(value)==t
                       for value,anchor in zip(s.measurements,s.anchors)):
                    continue
            else:
                continue
            try:
                value = float(t)
            except ValueError:
                continue
            s.table_features.append(dict(label=name, nominal=value, unit=unit,
                                         ax=(a+b)/2, ay=297-y+dy*.5, spacing=dy))
        y-=dy


def _tilted(part):
    # A rotation about assembly Z preserves the local axis. A swept pipe
    # has no single local axis, even when its placement is the identity.
    return bool(part and (part["operation"]=="pipe" or
                any(angle%180 for angle in part.get("rotation",[])[:2])))


def _schedule(s,receipt,group,groups,spans,stations,part,method):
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
    elif part and part["operation"] in {"bolt_row","nut_row"} and "radius" in p:
        # The CAD primitive uses r for the nominal shank or through bore,
        # not the circumscribed hexagon. Its six vertices lie on Ø3.7r.
        bolt=part["operation"]=="bolt_row"
        r=p["radius"]
        rows=[("杆部直径" if bolt else "名义孔径","d",num(2*r)),
              ("六角对边","s",num(1.85*r*3**.5)),
              ("头部高度" if bolt else "螺母厚度","k" if bolt else "m",num((1.28 if bolt else 1.55)*r))]
        if bolt:
            rows.extend([("夹持长度","g",num(p["grip"])),("杆部长度","l",num(p["grip"]+2*r))])
        _table(s,"紧固件尺寸    /    螺纹待核",("项目","代号","数值"),rows)
    elif group or len(groups)==1:
        rows=[]
        if method=="analytic-keyseat":
            cut=part["cuts"][0]
            width,height,length=cut["parameters"]["size"]
            _,y,z=cut["position"]
            rows.extend([("键槽宽","b",num(width)),("键槽长","L1",num(length)),
                         ("轴端至槽起点","a",num(z-length/2)),
                         ("槽底至对侧母线","D−t",num(p["radius"]+y-height/2))])
        if _tilted(part) and "height" in p:
            rows.append(("局部轴向长度","L",num(p["height"])))
        for cut in (part or {}).get("cuts",[]):
            if cut.get("operation")=="cylinder_row" and not any(cut.get("rotation",[])[:2]):
                c=cut["parameters"]
                rows.extend([("均布孔数","n",str(c["count"])),("孔分布圆直径","PCD",num(2*c["orbit_radius"])),
                             ("孔径","d",num(2*c["radius"]))])
        for k,desc,symbol,mul in [("radius","外径","D",2),("outer_radius","外径","D",2),
                       ("inner_radius","内径","d",2),("bore_radius","内孔","d",2),
                       ("tip_radius","叶尖半径","R",1),("root_radius","叶根半径","r",1),("teeth","齿数","Z",1)]:
            if isinstance(p.get(k),(float,int)) and p[k]>0:
                t=num(p[k]*mul)
                if not any(a["diameter"] and num(v)==t for a,v in zip(s.anchors,s.measurements)):
                    rows.append((desc,symbol,t))
        if rows:
            _table(s,"结构尺寸",("项目","代号","数值"),rows)
    else:
        modules={}
        for family in groups.values():
            for entry in family:
                if entry.get("module"):
                    modules.setdefault(entry["module"],[]).append(entry)
        if 1<len(modules)<=11 and sum(map(len,modules.values()))==sum(map(len,groups.values())):
            rows=[(name,str(len({item["group"] for item in members})),str(len(members)))
                  for name,members in modules.items()]
            _table(s,f"整机明细    /    共 {len(groups)} 组    {sum(map(len,groups.values()))} 件",
                   ("总成","零件组","装配件数"),rows)
            return
        rows=[(label(k,receipt),str(len(items)),num(sum(i.get("volume_mm3",0) for i in items)/1000))
              for k,items in groups.items()]
        if len(rows)>8:
            rows=rows[:7]+[("另 "+str(len(groups)-7)+" 类","见零件清单","—")]
        _table(s,"装配明细    /    共 "+str(sum(map(len,groups.values())))+" 件",("名称","件数","总体积 (cm³)"),rows)


def make_sheet(receipt, views, groups, group, options, code, folder, *, node=None, projector=None,
               orientation=(0,0)):
    lower,upper=views["bounds_mm"]
    spans=[hi-lo for hi,lo in zip(upper,lower)]
    dx,dy,dz=spans
    f=_factor(max(dz/190,dy/66,dx/66,1e-6))
    s=Sheet(f)
    section=bool(views.get("section"))
    section_mode=views.get("section_mode")
    dimension_prefix=SECTION_SUFFIXES.get(section_mode, "S" if section else "P")
    qty=len(groups[group]) if group and node is None else 1
    _titleblock(s, options, receipt, code, section, group, qty, node,
                section_mode=section_mode, orientation=orientation if any(orientation) else None)
    if node and groups[group][0].get("part_no"):
        # Include the shared geometry ID and module, while retaining the unique occurrence name.
        row=groups[group][0]
        s.text(106,280,row["module"]+"  /  "+row["part_no"],3.5,fit=98)
    front=views["section"] if section else views["front"]
    top=views["top"]
    end=views["end"]
    cx,cy,cz=[(a+b)/2 for a,b in zip(lower,upper)]
    def front_xy(z,y):return 131+(z-cz)/f,224+(y-cy)/f
    def top_xy(z,x):return 131+(z-cz)/f,121+(x-cx)/f
    def end_xy(x,y):return 329+(x+cx)/f,224+(y-cy)/f
    parts=receipt["spec"]["parts"]
    part=next((p for p in parts if p["name"]==group),parts[0] if len(parts)==1 else None)
    if node and projector is not None:
        part=projector.definition(projector.parts[node]) or part
    machine=receipt.get("machine") or {}
    stations=machine.get("stations",[]) if not group else []
    if not stations or not all(k in stations[0] for k in ("index","start_mm","end_mm","diameter_mm")):
        stations=[]
    tilted=_tilted(part)
    op=(part or {}).get("operation")
    round_view=views["method"] in {"analytic-coaxial-solids","analytic-revolution"}
    round_part=bool(part and not tilted and op in {"tube","cylinder","cylinder_row","aero_disk","revolve"}
                    and (round_view or abs(dx-dy)<max(dx,dy)*1e-4))
    # Centerlines are geometric axes, not merely the world origin inside a bounding box.
    axis=round_view or round_part or bool(stations) or bool(machine.get("radial_profile") and not group)
    ax,ay=(cx,cy) if op=="cylinder_row" else tuple((part or {}).get("position",[0,0,0])[:2]) if round_part else (0,0)
    if views["method"]=="analytic-hex-fastener":
        axis=True
        ax,ay=cx,cy
    if section_mode:
        axis=True
        ax,ay=views["axis_mm"]
        ay=front.get("axis_y_mm",ay)
    s.view(front,front_xy,(None,ay) if axis else None)
    s.view(top,top_xy,(None,ax) if axis else None)
    s.view(end,end_xy,(-ax,ay) if axis else None)
    if views.get("right") and dz/f<38:
        s.view(views["right"],lambda u,v:(61+(u-cx)/f,224+(v-cy)/f),(0,0))
        s.text(61,175,"右视图",3.5,"TABLE",center=True)
    if section:
        cutting_plane(s,131-dz/(2*f),131+dz/(2*f),top_xy(cz,front["plane_x_mm"])[1],
                      section_mode=section_mode)

    def dim(p1,p2,offset,*,vertical=False,diameter=False,label):
        measured=(p2[int(vertical)]-p1[int(vertical)])*f
        if measured<=1e-6:
            return
        identity=[label,num(measured),vertical,diameter]
        if section_mode and any(orientation):
            identity.extend(orientation)
        token=sha256(json.dumps(identity).encode()).hexdigest()[:12]
        key=f"{dimension_prefix}{len(s.anchors)+1}-{token}"
        tolerance=options.get("deviations",{}).get(key)
        if tolerance and limits(measured,tolerance)[0]<0:
            raise ValueError("下极限尺寸不能小于零")
        s.dim(p1,p2,offset,vertical=vertical,diameter=diameter,label=label,tolerance=tolerance)
        s.anchors[-1].update(key=key,tolerance=tolerance)

    a,b,c,d=front["bounds"]
    left,low=front_xy(a,b)
    right,high=front_xy(c,d)
    is_round=bool((round_part or stations) and abs((d-b)-dy)<1e-4 and abs((b+d)/2-ay)<1e-4)
    dim((left,high),(right,high),high+9,label="Z 向包络" if tilted else "轴向总长")
    dim((left,low),(left,high),left-11,vertical=True,diameter=is_round,
        label="外径" if is_round else "Y 向包络")
    a,b,c,d=top["bounds"]
    x,y=top_xy(a,b)
    if not is_round:
        dim((x,y),top_xy(a,d),x-11,vertical=True,label="X 向包络")
    profile=machine.get("radial_profile")
    if profile and group!="impeller_blades" and profile.get("bolt_holes_px"):
        dims=machine["dimensions_mm"]
        k=dims["outer_diameter"]/2/profile["radius_px"]
        r=dims["bolt_circle_diameter"]/2
        s.circle(*end_xy(0,0),r/f,"CENTER")
        for u,v,rh in profile["bolt_holes_px"]:
            x,y=end_xy(-u*k,v*k)
            h=rh*k/f+1.8
            s.center_cross(x,y,x-h,y-h,x+h,y+h)
        dim(end_xy(-r,0),end_xy(r,0),224+dy/(2*f)+8,diameter=True,label="孔分布圆直径")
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
    circles=sorted({r for u,v,r in end["circles"]
                    if abs(u+ax)+abs(v-ay)<1e-4 and r>0 and (axis or profile)})
    if profile and group!="impeller_blades":
        dims=machine["dimensions_mm"]
        circles=[dims[k]/2 for k in ("bore_diameter","hub_diameter" if group=="main_shaft" else "outer_diameter") if dims.get(k)]
    drawn={num(v) for v,a in zip(s.measurements,s.anchors) if a["diameter"]}
    circles=[r for r in circles if num(2*r) not in drawn]
    for i,r in enumerate(circles[:1]+([circles[-1]] if len(circles)>1 else [])):
        diameter_label="端视圆直径"
        if op=="tube" and not tilted:
            diameter_label="内径" if abs(r-part["parameters"]["inner_radius"])<1e-5 else "外径"
        # Separate concentric diameter dimensions so that the extension lines of
        # a large rim cannot run through a displaced small-bore label.
        side = -1 if i==0 and len(circles)>1 else 1
        dim(end_xy(-ax,ay-r),end_xy(-ax,ay+r),329+side*(dx/(2*f)+10),vertical=True,diameter=True,
            label=diameter_label)
    if stations:
        last=-100
        for r in stations:
            u,v=r["start_mm"],r["end_mm"]
            x1,y1=front_xy(u,-r["diameter_mm"]/2)
            x2,_=front_xy(v,0)
            if x2-x1>=11 and x1>=last:
                dim((x1,y1),(x2,y1),low-9,label=f"第{r['index']}轴段长度")
                last=x2-.1
    # Basic orthographic views in their standard positions need no captions.
    s.table_features=[]
    _schedule(s,receipt,group,groups,spans,stations,part,views["method"])
    iso=False
    if node and not s.table_features and projector is not None and not profile and not stations:
        from .drafting_iso import draw_iso
        iso=draw_iso(s, projector, node)
    for_view={k for k in options.get("deviations",{}) if k.startswith(dimension_prefix)}
    if for_view.difference(a["key"] for a in s.anchors):
        raise ValueError("尺寸偏差与当前图样不匹配，请重新载入图纸并核对尺寸")
    flags=review(s,code,node,section,options,[dz,dy,dx],views["method"])
    if section_mode:
        flags.update(section_mode=section_mode, cutting_plane="A—A", axis_mm=[ax,ay],
                     section_plane_x_mm=front["plane_x_mm"], section_axis=orientation[0],
                     section_angle=orientation[1])
        flags.update({key:views[key] for key in ("section_normal_xyz","section_up_xyz") if key in views})
    flags["isometric"]=bool(iso)
    verify_layout(s,flags)
    return {**s.save(folder), "qty":qty, "table_features": s.table_features if node else [],
            "note_anchors":s.note_anchors, "drafting":flags}


def _drawing_groups(projector, receipt):
    groups=projector.groups
    if not hasattr(projector,"drawing_groups"):
        labels={p["id"]:p.get("label") for p in (receipt.get("machine") or {}).get("components",[]) if "id" in p}
        projector.drawing_groups=[dict(group=k,label=labels.get(k) or label(k,receipt),qty=len(v),
                                       **{key:v[0][key] for key in ("module","part_no") if v[0].get(key)})
                                  for k,v in groups.items()]
    return projector.drawing_groups


def drawing(receipt, folder, *, group=None, section=False, section_mode=None, section_axis=0,
            section_angle=0, options=None, node=None, projector=None):
    """Draw the assembly, one BOM group representative, or the exact selected instance.

    The caller can reuse a DrawingProjector for successive sheets of one assembly.
    P-prefixed identifiers use the one-based index in the original BOM, independent
    of enumeration order or groups selected by the caller.
    """
    from .drawing_views import DrawingProjector
    if not isinstance(section,bool) or any(v is not None and not isinstance(v,str) for v in (group,node)):
        raise ValueError("请选择有效视图和部件")
    if section_mode is not None and section_mode not in ("full","half"):
        raise ValueError("请选择轴向全剖或轴向半剖")
    if projector is not None and any(projector.files.get(k)!=receipt["files"].get(k) for k in ("bom","glb")):
        raise ValueError("投影器与装配文件不一致")
    if projector is None:
        projector=DrawingProjector(receipt)
    groups=projector.groups
    bom_index=projector.bom_index.get(node)
    if node is not None:
        if bom_index is None:
            raise ValueError("未在当前装配中找到该实体")
        entry=projector.parts[node]
        if group is not None and group!=entry["group"]:
            raise ValueError("实体与零件组不匹配")
        group=entry["group"]
    if group is not None and group not in groups:
        raise ValueError("未在当前装配中找到该零件")
    defaults=_options({},receipt,group)
    fields=_options(options if options is not None else {},receipt,group)
    fingerprint=projector.fingerprint
    number=f"P{bom_index:04d}" if node is not None else f"{list(groups).index(group)+1 if group else 0:03d}"
    orientation=section_orientation(section_axis,section_angle) if section_mode and not group else (0,0)
    suffix=section_suffix(section_mode,*orientation) if section_mode else "S" if section else ""
    code=f"{fingerprint}-{number}"+(f"-{suffix}" if suffix else "")
    revision=REV+"-tol2" if fields["deviations"] else REV
    if node and entry.get("part_no"):
        revision+="-ct1"
    if not node and (receipt.get("machine") or {}).get("family")=="civil_turbofan":
        revision+="-assembly2"
    key=sha256(json.dumps([revision,code,fields,scale_description(receipt)],sort_keys=True).encode()).hexdigest()[:20]
    output=Path(folder)/"drawings"/key
    index=output/"sheet.json"
    with _lock:
        if index.is_file() and (output/"sheet.dxf").is_file() and (output/"sheet.svg").is_file():
            cached=json.loads(index.read_bytes())
            if "parts" not in cached:
                cached["parts"]=_drawing_groups(projector, receipt)
            if section_mode:
                cached.update(section_axis=orientation[0],section_angle=orientation[1])
            return cached,output
        selected=node if node is not None else (groups[group][0]["name"] if group else None)
        views=projector.project(
            selected,section_mode=section_mode,section_axis=orientation[0],section_angle=orientation[1]
        ) if section_mode else projector.project(selected,section=section)
        if section_mode and not views.get("section"):
            raise ValueError("轴向剖切面没有穿过当前实体，请选择其他部件或返回三视图")
        if section and not views.get("section"):
            raise ValueError("该零件在所选平面上无有效断面，请查看三视图")
        meta=make_sheet(receipt,views,groups,group,fields,code,output,node=node,projector=projector,orientation=orientation)
        meta.update(code=code,options=fields,defaults=defaults,section=bool(section or section_mode),group=group,
                    node=selected,instance=node is not None,bom_index=bom_index,
                    method=views["method"],basis=scale_description(receipt),
                    parts=_drawing_groups(projector, receipt))
        if section_mode:
            meta.update(section_mode=section_mode,section_axis=orientation[0],section_angle=orientation[1])
        (output/"drafting.json").write_text(json.dumps(meta["drafting"],ensure_ascii=False,indent=2),encoding="utf8")
        # Large assemblies share one directory. Store only data specific to this revision.
        saved={k:v for k,v in meta.items() if k!="parts"} if len(groups)>128 else meta
        index.write_text(json.dumps(saved,ensure_ascii=False,allow_nan=False),encoding="utf8")
        return meta,output
