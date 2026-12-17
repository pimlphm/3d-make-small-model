"""A3 landscape drafting conventions and independent review flags. All positions in paper mm."""
from decimal import Decimal
import math
import re

from .drawing_sheet import _width, num

FORMAT = "A3-GB-01"
FRAME = (10, 10, 410, 287)
TITLE = (230, 10, 410, 66)
BASIS = ("GB/T 14689-2008", "GB/T 10609.1-2008", "GB/T 14690-1993",
         "GB/T 4457.4-2002", "GB/T 4458.1-2002", "GB/T 4458.4-2003",
         "GB/T 4458.5-2003", "GB/T 4458.6-2002")
SECTION_NAMES = {"full": "轴向全剖", "half": "轴向半剖"}
SECTION_SUFFIXES = {"full": "F", "half": "H"}


def section_orientation(axis=0, angle=0):
    if type(axis) is not int or axis < 0:
        raise ValueError("请选择有效的剖切轴系")
    if type(angle) not in (int, float) or not 0 <= angle <= 360:
        raise ValueError("剖切角度须在 0° 至 360° 内")
    return axis, round(float(angle), 6) % 360


def section_angle_text(angle):
    return f"{angle:.6f}".rstrip("0").rstrip(".")


def section_suffix(mode, axis, angle):
    if not axis and not angle:
        return SECTION_SUFFIXES[mode]
    return f"{SECTION_SUFFIXES[mode]}-A{axis+1}-R{section_angle_text(angle).replace('.', 'p')}"


def ratio(f):
    return "1:"+num(f) if f >= 1 else num(1/f)+":1"


def deviations(data):
    if not isinstance(data, dict) or len(data) > 128:
        raise ValueError("尺寸偏差格式错误")
    clean = {}
    for key, pair in data.items():
        if not isinstance(key, str) or not re.fullmatch(r"[PSFH][0-9]{1,3}-[0-9a-f]{12}", key):
            raise ValueError("缺少图样尺寸标识")
        if (not isinstance(pair,list) or len(pair)!=2 or
                not all(type(v) in (int,float) and abs(v)<=10000 and math.isfinite(v) and
                        round(v, 6)==v for v in pair) or pair[0] >= pair[1]):
            raise ValueError("请填写有效的上下偏差，下偏差须小于上偏差，最多 6 位小数")
        clean[key]=pair
    return clean


def limits(nominal, pair):
    """Use the displayed basic dimension, exactly as in the inspection report."""
    return [float(Decimal(num(nominal))+Decimal(str(v))) for v in pair]


def _projection(s):
    # Smaller end faces the observer of the left view, drawn on the right.
    y = 59
    s.path([(349,y-2.5),(359,y-5),(359,y+5),(349,y+2.5),(349,y-2.5)],"FRAME")
    for r in (5,2.5):
        s.circle(366.5,y,r,"FRAME")
    s.line(347,y,373,y,"CENTER")
    s.line(366.5,53,366.5,65,"CENTER")


def title_block(s, options, code, section, group, qty, node, basis, *, section_mode=None, orientation=None):
    # Unbound sheet. Centering marks intentionally straddle the drawing frame.
    s.box(*FRAME)
    for a,b,c,d in [(210,0,210,15),(210,282,210,297),(0,148.5,15,148.5),(405,148.5,420,148.5)]:
        s.line(a,b,c,d,"FRAME")
    s.line(10,66,410,66,"FRAME")
    s.line(230,10,230,66,"FRAME")
    s.line(298,10,298,66,"FRAME")
    s.line(345,10,345,66,"FRAME")
    # 180 x 56 title block. Empty spaces are reserved for actual sign-offs.
    def cell(x0,x1,y,val,h=3.5,layer="NOTES"):
        s.text((x0+x1)/2,y,val,h,layer,center=True,fit=x1-x0-2)
    for y in range(17,66,7):
        s.line(230,y,298,y,"FRAME" if y==38 else "TABLE")
    edges=(230,240,250,273,285,298)
    for a,b,t in zip(edges,edges[1:],("标记","处数","更改文件号","签字","日期")):
        if a>230:
            s.line(a,38,a,66,"TABLE")
        cell(a,b,41.5,t,3.5)
    for x in (245,276):
        s.line(x,10,x,38,"TABLE")
    for i,k in enumerate(("设计","校核","审核","批准")):
        cell(230,245,34.5-7*i,k)
    cell(245,276,34.5,options["designer"])
    cell(276,298,34.5,options["date"],2.5)
    for y in (17,24,31,38,45,52,59):
        s.line(298,y,345,y,"FRAME" if y in (38,52) else "TABLE")
    s.line(314,10,314,52,"TABLE")
    cell(298,345,62.5,"材  料")
    cell(298,345,55.5,options["material"])
    for i,(k,v) in enumerate((("比例",ratio(s.f)),("数量",str(qty)),("单位","mm"),
                              ("图幅","A3"),("版次",options["revision"]),("页次","1 / 1"))):
        cell(298,314,48.5-i*7,k)
        cell(314,345,48.5-i*7,v)
    for y in (24,38,52):
        s.line(345,y,410,y,"FRAME")
    _projection(s)
    cell(374,410,59,"第一角法")
    cell(345,410,45,options["organization"],3.5)
    cell(345,410,31,options["title"],5)
    cell(345,410,17,code,5)
    # Preserve full identifiers outside the compact signature area.
    s.text(16,280,node or options["title"],3.5,fit=186)
    section_name = SECTION_NAMES.get(section_mode, "断面" if section else "")
    if orientation is not None:
        axis, angle = orientation
        section_name += f" · 轴 {axis+1} / {section_angle_text(angle)}°"
    s.text(216,280,("单件图" if node else "零件图" if group else "装配图")+
           ("   /   "+section_name if section_name else ""),3.5,fit=80 if orientation else 66)
    s.text(307,280,"设计草图    未审定，禁止直接投产",3.5,"VERIFY",fit=94)
    s.text(16,58,"技术要求",5)
    s.text(86,58,basis,3.5,"VERIFY",fit=136)
    s.note_anchors=[]
    for i,line in enumerate(options["notes"]):
        y=45.8-9.8*i
        s.text(15,y,str(i+1)+".",3.5,"TABLE")
        s.text(26,y,line,3.5,fit=185)
        s.note_anchors.append(dict(x=26+min(185,3.5*_width(line)),y=297-y))


def cutting_plane(s, x1, x2, y, *, section_mode=None):
    """End marks on plan. The section is viewed towards +X, up on plan."""
    for x,sign in ((x1-7,1),(x2+7,-1)):
        s.line(x,y,x+sign*6,y,"FRAME")
        s.line(x,y-10,x,y,"TABLE")
        points = [(x-.65,y-3),(x,y),(x+.65,y-3)]
        if section_mode:
            s.triangle(points, "FRAME")
        else:
            s.path(points+[points[0]], "FRAME")
        s.text(x,y-14,"A",5,center=True)
    s.text(131,273 if section_mode else 268,"A—A",5,center=True)


def review(s, code, node, section, options, view_spans, method):
    dims=len(s.measurements)
    cfg=sum("tolerance" in a and a["tolerance"] is not None for a in s.anchors)
    pending=["校核、审核与批准", "形位公差、基准和表面结构", "工艺与热处理要求"]
    if options["material"]=="待核定":
        pending.insert(0,"材料")
    if cfg<dims:
        pending.insert(0,f"未设独立尺寸偏差 {dims-cfg} 项，核对一般公差的适用范围")
    if "GLB" in method:
        pending.append("网格投影须与三维精确表面复核")
    if not options["designer"] or not options["date"]:
        pending.append("设计人员与日期")
    return dict(format=FORMAT, code=code, node=node, standards=list(BASIS),
                revision=options["revision"], frame_mm=list(FRAME), title_mm=list(TITLE),
                projection="第一角法", scale=ratio(s.f), paper="A3", view_spans_mm=view_spans,
                section=section, toleranced=cfg, pending=pending, production_release=False)


def verify_layout(s, flags):
    """Check the actual entities before saving. These checks never grant approval."""
    import math
    from ezdxf.lldxf.const import VSF_LOCK_ZOOM
    if "A3" not in s.doc.layouts:
        raise ValueError("缺少 A3 图纸空间")
    layout=s.doc.layouts.get("A3")
    viewports=[v for v in layout.query("VIEWPORT") if v.dxf.layer=="SHEET_VIEWPORT"]
    dims=list(s.m.query('DIMENSION'))
    conditions=[
        ("A3 横向图幅", math.isclose(layout.dxf.paper_width,420) and math.isclose(layout.dxf.paper_height,297)),
        ("锁定视口与图签比例", len(viewports)==1 and bool(viewports[0].dxf.flags & VSF_LOCK_ZOOM) and
         math.isclose(viewports[0].dxf.view_height/viewports[0].dxf.height,s.f)),
        ("毫米模型空间", s.doc.units==4 and all(math.isclose(float(d.get_measurement()),v,abs_tol=1e-6)
                                                for d,v in zip(dims,s.measurements))),
        ("原生尺寸与预览一一对应",len(s.measurements)==len(s.anchors)==len(dims)>0),
        ("无效尺寸排查",all(v>0 and math.isfinite(v) for v in s.measurements)),
        ("粗细线宽比",s.doc.layers.get("OUTLINE").dxf.lineweight==2*s.doc.layers.get("DIM").dxf.lineweight),
        ("比例系列",any(math.isclose(s.f / 10**math.floor(math.log10(s.f)),n) for n in (1,2,5,10))),
        ("图号与图签",any(t.dxf.text==flags["code"] for t in s.m.query('TEXT'))),
    ]
    flags["checks"]=[{"name":k,"passed":bool(v)} for k,v in conditions]
    failures=[k for k,v in conditions if not v]
    if failures:
        raise ValueError("图纸结构检查未通过，请复核"+"、".join(failures))
