"""A3 mechanical sheets with editable model-space geometry in millimetres."""
from html import escape
import math
from pathlib import Path
import unicodedata
import re

import ezdxf
from ezdxf.enums import MTextLineAlignment, TextEntityAlignment
from ezdxf.lldxf.const import VSF_CURRENTLY_ALWAYS_ENABLED, VSF_LOCK_ZOOM

PAPER_MM = (420, 297)
PAPER_CENTER = (PAPER_MM[0] / 2, PAPER_MM[1] / 2)
VIEWPORT_LAYER = "SHEET_VIEWPORT"
DIM_TEXT_HEIGHT = 3.5
DIM_TOL_HEIGHT = 2.5
DIM_ARROW_SIZE = 2.1
DIM_TEXT_GAP = .75
THICK_LINEWEIGHT = 50
THIN_LINEWEIGHT = 25
DASH_PATTERN = {"HIDDEN": (2.5, 1), "CENTER": (10, 1, 1, 1)}

LAYERS = {
    "OUTLINE": (7, THICK_LINEWEIGHT, "Continuous", "#000000"),
    "HIDDEN": (7, THIN_LINEWEIGHT, "M3D_DASH", "#000000"),
    "CENTER": (7, THIN_LINEWEIGHT, "M3D_AXIS", "#000000"),
    "SECTION": (7, THIN_LINEWEIGHT, "Continuous", "#000000"),
    "DIM": (7, THIN_LINEWEIGHT, "Continuous", "black"),
    "DIM_TOL": (7, THIN_LINEWEIGHT, "Continuous", "#000000"),
    "NOTES": (7, THIN_LINEWEIGHT, "Continuous", "#000000"),
    "FRAME": (7, THICK_LINEWEIGHT, "Continuous", "#000000"),
    "TABLE": (7, THIN_LINEWEIGHT, "Continuous", "#000000"),
    "VERIFY": (7, THIN_LINEWEIGHT, "Continuous", "#000000"),
}
LABELS = {"fan_rotor":"风扇动叶","fan_disk":"风扇轮盘","main_shaft":"主轴","high_pressure_shaft":"高压轴",
          "intermediate_pressure_shaft":"中压轴","inlet_spinner":"进气整流锥","core_rotor_drum":"转子鼓筒",
          "inlet_lip":"进气唇口","outer_casing":"外机匣","outlet_centerbody":"排气中心体",
          "turbofan":"涡扇发动机","axial_turbine":"轴流涡轮","axial_compressor":"轴流压气机"}
def num(x):
    return f"{x:.3f}".rstrip("0").rstrip(".") if abs(x)>.0005 else "0"


def label(group, receipt):
    m = receipt.get("machine") or {}
    if not group:
        if receipt.get("hand_profile"):
            return "轮廓零件"
        kind = (receipt.get("recipe") or {}).get("model_kind") or (receipt.get("structure_graph") or {}).get("engine_kind")
        return m.get("family_label") or LABELS.get(kind) or receipt["spec"]["name"]
    for item in m.get("components", []):
        if item.get("id")==group:
            return item.get("label") or group
    match=re.fullmatch(r"(compressor|turbine)_(rotor|stator)_(\d+)(_disk)?",group)
    if match:
        return ("压气机" if match[1]=="compressor" else "涡轮")+f"第 {match[3]} 级"+(
            "轮盘" if match[4] else "动叶" if match[2]=="rotor" else "静叶")
    return LABELS.get(group,group.replace("_"," "))


def scale_description(receipt):
    machine=receipt.get("machine") or {}
    basis=machine.get("scale_status")
    if (receipt.get("metrics") or {}).get("source")=="reference-template":
        return "机型库示例 · 尺寸和数量均为示例值"
    if basis=="dxf-units":
        return "DXF 图纸单位换算 · 截面假设待核"
    if basis=="specified-diameter":
        return "外径已校准 · 厚度为假设值"
    if basis=="specified-length":
        return "全长已校准 · 其余按图比例"
    if basis=="nominal-unscaled" and machine.get("radial_profile"):
        return "外径暂定 300 mm · 厚度为假设值"
    if basis=="nominal-unscaled":
        return "比例草模 · 未校准尺寸"
    if "annotation" in (machine.get("parameter_basis") or {}).get("dimensions_mm",{}).values():
        return "部分尺寸来自标注 · 余项估算"
    if receipt.get("hand_profile"):
        return "按平面轮廓与设定厚度建模"
    return "概念尺寸 · 按三维模型投影"


def default_notes(receipt, group=None):
    part=next((p for p in receipt["spec"]["parts"] if p["name"]==group),None)
    op=part["operation"] if part else ""
    name=(group or (receipt.get("machine") or {}).get("family") or
          (receipt.get("recipe") or {}).get("model_kind") or (receipt.get("structure_graph") or {}).get("engine_kind") or "").lower()
    p=(part or {}).get("parameters",{})
    if not group and name=="civil_turbofan":
        specific=["各总成及单件图号见装配实例表，逐项核对台套数量与装配位置。",
                  "复核双轴同轴度、支承站位、机匣连接和各级间隙，附件内部待补充。"]
    elif op in {"bolt_row","nut_row"} and "radius" in p:
        d=num(2*p["radius"])
        flats=num(1.85*p["radius"]*math.sqrt(3))
        if op=="bolt_row":
            specific=[f"杆径 Ø{d} mm，夹持段长 {num(p['grip'])} mm，六角对边 {flats} mm。",
                      "复核头下过渡。螺纹仅示公称包络，牙型、螺距、强度等级及配合待核定。"]
        else:
            specific=[f"公称孔径 Ø{d} mm，六角对边 {flats} mm，复核支承面。",
                      "图示孔为螺纹包络，牙型、螺距、配合和强度等级待核定。"]
    elif name.endswith("_washer"):
        specific=["按内孔核对螺杆间隙和垫圈外径，核实支承面有效面积。","核对厚度、平面度和两端面平行度，孔口去毛刺。"]
    elif op=="cylinder_row" and (part or {}).get("cuts"):
        specific=["以套筒内孔和端面为基准，核对壁厚及内外圆的同轴度。","核实轴向定位和相邻件配合，复核边缘倒角及表面质量。"]
    elif "_bracket" in name:
        specific=["两侧圆柱座面依配合实体核对半径和中心距。","核查座面贴合、紧固方式与附件周边空间，避免局部干涉。"]
    elif "seal" in name:
        specific=["以内孔和定位端面复核封严环的径向尺寸与轴向宽度。","按配合位置核定封严间隙、圆度、端面跳动和表面结构。"]
    elif "strut" in name and op=="airfoil_blade_row":
        specific=["按内外环柱面复核支板两端配合弧面。","核对支板截面、安装角度和端部接合，按三维实体复核。"]
    elif any(word in name for word in ("_bolt","_nut","_stud")):
        specific=["复核螺纹公称尺寸、螺距、等级和支承端面。","核对安装孔与配合件，螺纹细节另行核定。"]
    elif "rollers" in name and op=="cylinder_row":
        specific=[f"滚子公称直径 Ø{num(2*p['radius'])} mm，长度 {num(p['height'])} mm。",
                  "核对圆度、母线及两端修形，滚道配合和分组选配要求待审。"]
    elif "_race" in name:
        specific=["核对滚道相对配合面的同轴度及端面跳动。","核定滚道修形、表面硬度、淬硬层深度和装配游隙。"]
    elif name.endswith("_key"):
        specific=["复核平键宽、高和有效长度，检查两侧工作面的平行度。","与轴及轮毂键槽配对检查，顶隙和配合等级待核定。"]
    elif "spoke" in name:
        specific=["以轮毂侧和轮缘侧弧面为定位依据，核对两端曲率。","检查弧形过渡、端部贴合和同轮各轮辐质量差。"]
    elif "slot_liner" in name or "winding" in name:
        specific=["按槽形核对包络、长度与绝缘间隙。","本图为安装包络，导体截面、匝数及绝缘体系另定。"]
    elif "coupling_pin" in name or "coupling_bush" in name:
        specific=["按柱销中心线检查外圆、端面和套孔配合。","核对弹性套接触长度、压垫位置和轴向间隙。"]
    elif any(word in name for word in ("strut","stand","saddle")):
        specific=["两端贴合轮廓按配合件曲面核对，保留定位基准。","检查支承面和接合面，不得侵入旋转件工作间隙。"]
    elif op=="airfoil_blade_row":
        specific=["叶根、叶中、叶尖为设计截面，最终座面按 STEP 实体核对。","核对扭转和前后缘，复核叶根与叶座的贴合及相邻件间隙。"]
    elif op=="extrude" and ("blade" in name or "vane" in name):
        specific=["按叶片型线和端面定位，核对弯曲方向和进出口边。","复核叶片厚度分布、安装位置及端部接合面。"]
    elif op=="revolve":
        specific=["按回转轴线和定位端面装夹，复核各档外径及轴向台阶。","核对接合面、过渡轮廓及端面跳动。"]
    elif op=="tube" and "flange" not in name and "shaft" not in name:
        specific=["以配合圆柱面和端面为基准，复核内外径和壁厚。","核对两端定位面、同轴度及相邻件的装配间隙。"]
    elif "blade" in op or "blade" in name or "vane" in name:
        specific=["叶型按三维曲面加工，检查根、中、尖截面及扭角。","保护前后缘，检查叶根过渡和表面缺陷，成组复核质量差。"]
    elif "flange" in name or (receipt.get("machine") or {}).get("radial_profile") and group=="main_shaft":
        specific=["以内孔和定位端面为基准，复核外圆跳动及端面平行度。","孔系、键槽如有，按核定分度及配合要求加工，清理孔口。"]
    elif "pulley" in name:
        specific=["以配合孔定位，同次装夹车削带槽和轮缘，复核槽角、槽距及节径。",
                  "检查各槽相对基准轴线的径向跳动与侧面摆差，槽面不得有毛刺或划伤。"]
    elif "flywheel" in name:
        specific=["以轮毂孔及端面为基准复核轮缘同轴度，检查轮辐根部过渡和表面缺陷。",
                  "复测轮缘跳动和质量偏心，按核准方案校核强度与动平衡。"]
    elif "coupling" in name:
        specific=["按配对基准加工两半联轴器，复测两端内孔、法兰端跳及销孔分布圆。",
                  "检查柱销与弹性套配合、轴向间隙及对中，核实弹性材料和额定转矩。"]
    elif "blower" in name or "crossflow" in name:
        specific=["复核叶片安装角、旋向和周向分度，检查支承座及轮毂的同轴度。",
                  "检查转子与蜗舌或导流板间隙，复测端面跳动，按核准要求校核平衡。"]
    elif "turbocharger" in name:
        specific=["复查共轴两端的叶根过渡、进排气蜗壳接口和各叶尖间隙。",
                  "按核定基准复测轴颈及叶轮跳动，两轮与轴组成转子后校核平衡。"]
    elif "shaft" in name or "disc_rotor" in name:
        specific=["以轴颈公共轴线为基准，精加工后复测各档轴径及径向跳动。","检查轴肩端面跳动、轴向定位尺寸和过渡圆角，保护配合面。"]
    elif "gear" in name:
        specific=["按核定齿形加工，以内孔定位，检查齿厚、齿距与径向跳动。","齿制、模数、压力角、热处理和齿面硬度须另行确认。"]
    elif "compressor" in name or "impeller" in name or "rotor" in name or "fan" in name or "turbine" in name:
        specific=["复核各排叶片数量、旋向和安装角，检查叶根过渡与叶尖间隙。","以转轴基准复检径向、端面跳动，装配后按批准要求校核平衡。"]
    elif op in {"tube","aero_disk","revolve","cylinder"} or "disk" in name:
        specific=["按公共回转轴线装夹，精车外圆和端面，复核配合尺寸。","检查端面与径向跳动，孔口去毛刺，不得损伤定位面。"]
    elif receipt.get("hand_profile") or op=="profile_extrude":
        specific=["以主平面及定位边为基准，核对外轮廓、厚度和孔位。","加工后检查平面度、孔径及边缘缺陷，保持定位面完好。"]
    else:
        specific=["按核定基准加工定位面和安装孔，复检配合尺寸及形位偏差。","装配时核对定位面和连接关系，检查运动间隙与干涉。"]
    # A cutter's height can exceed the part thickness. Only its pitch and
    # diameter describe the pattern independently of the final intersection.
    for cut in (part or {}).get("cuts",[]):
        if cut["operation"]=="cylinder_row":
            c=cut["parameters"]
            specific[1]=(f"孔阵列 {c['count']} × Ø{num(2*c['radius'])} mm，"
                         f"分度圆 Ø{num(2*c['orbit_radius'])} mm，深度及配合待复核。")
            break
    return [*specific,"清除毛刺、切屑与油污，锐边按核定工艺倒钝，成品防护。",
            "投产前确认材料、热处理、粗糙度、公差及验收限值。"]


def _width(s):
    return sum(1 if unicodedata.east_asian_width(c) in "FWA" else .61 for c in s)


def _clean(s):
    return re.sub(r"[\x00-\x1f\\<>%{}]"," ",str(s)).strip()


def _factor(ratio):
    """Choose the largest fitting drawing scale in the GB/T 14690 first series."""
    exponent = math.floor(math.log10(ratio))
    for multiplier in (1, 2, 5, 10):
        factor = float(f"{multiplier}e{exponent}")
        if factor >= ratio:
            return factor


def _svg_points(points):
    return " ".join(f"{x:.4f},{PAPER_MM[1] - y:.4f}" for x, y in points)


def _svg_dash(layer):
    pattern = DASH_PATTERN.get(layer)
    if not pattern:
        return ""
    return ' stroke-dasharray="' + " ".join(str(length) for length in pattern) + '"'


def _dimension_label(renderer):
    return renderer.measurement.text.replace("%%c", "Ø").replace("%%C", "Ø")


def _tolerance_labels(tolerance):
    return [tolerance.text] if tolerance.text else [tolerance.text_upper, tolerance.text_lower]


class Sheet:
    def __init__(self, factor):
        self.f=factor
        self.doc=ezdxf.new("R2010",units=4)
        self.doc.header["$MEASUREMENT"]=1
        self.doc.header["$INSUNITS"]=4
        self.doc.header["$LWDISPLAY"]=1
        # Pattern lengths below are already expressed in model units.
        self.doc.header["$PSLTSCALE"]=0
        self.m=self.doc.modelspace()
        for layer, pattern in DASH_PATTERN.items():
            segments = [length * factor * (-1 if index % 2 else 1)
                        for index, length in enumerate(pattern)]
            self.doc.linetypes.add(LAYERS[layer][2], pattern=[sum(pattern) * factor, *segments])
        for name,(color,weight,ltype,_) in LAYERS.items():
            self.doc.layers.add(name=name,color=color,linetype=ltype,lineweight=weight)
        style=self.doc.styles.new("M3D_CN",dxfattribs={"font":"simhei.ttf"})
        self.doc.dimstyles.new("M3D_MM",dxfattribs={"dimtxt":DIM_TEXT_HEIGHT,"dimscale":factor,"dimasz":DIM_ARROW_SIZE,
             "dimexo":.8,"dimexe":1.5,"dimgap":DIM_TEXT_GAP,"dimdec":3,"dimzin":8,"dimtad":1,
             "dimtih":0,"dimtoh":0,"dimlfac":1,"dimdsep":46,"dimtxsty":style.dxf.name,
             "dimlwd":THIN_LINEWEIGHT,"dimlwe":THIN_LINEWEIGHT})
        width, height = PAPER_MM
        self.svg=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
                  f'width="{width}mm" height="{height}mm">',
                  f'<rect width="{width}" height="{height}" fill="#fff"/>']
        self.measurements=[]
        self.anchors=[]
        self.doc.set_modelspace_vport(height=(height+13)*factor,center=self.xy(*PAPER_CENTER))
        self.doc.header["$EXTMIN"]=(0,0,0)
        self.doc.header["$EXTMAX"]=(*self.xy(*PAPER_MM),0)
        self._setup_paperspace()

    def _setup_paperspace(self):
        self.doc.layouts.rename("Layout1", "A3")
        paper = self.doc.layout("A3")
        paper.page_setup(size=PAPER_MM, name="ISO_full_bleed_A3")
        paper.dxf.plot_type = 5  # plot the layout
        paper.dxf.current_style_sheet = "monochrome.ctb"
        paper.use_standard_scale()
        paper.use_plot_styles()
        paper.print_lineweights()
        paper.scale_lineweights(False)
        paper.plot_viewport_borders(False)
        paper.plot_centered(False)  # sheet coordinates already start at the paper origin
        layer = self.doc.layers.add(VIEWPORT_LAYER, plot=False)
        layer.off()  # hide the boundary in the editor as well
        paper.add_viewport(
            center=PAPER_CENTER, size=PAPER_MM,
            view_center_point=self.xy(*PAPER_CENTER), view_height=PAPER_MM[1] * self.f,
            dxfattribs={"layer": VIEWPORT_LAYER, "flags": VSF_LOCK_ZOOM | VSF_CURRENTLY_ALWAYS_ENABLED},
        )
        self.doc.layouts.set_active_layout("A3")
        self.doc.header["$TILEMODE"] = 0

    def xy(self,x,y):
        return float(x)*self.f,float(y)*self.f

    def path(self,pts,layer="TABLE",*,draft=False,patterned=True):
        if len(pts)<2:
            return
        if not draft:
            p=[self.xy(x,y) for x,y in pts]
            attrs = {"layer": layer}
            if not patterned:
                attrs["linetype"] = "Continuous"
            if len(p)==2:
                self.m.add_line(*p,dxfattribs=attrs)
            else:
                self.m.add_lwpolyline(p,dxfattribs=attrs,close=p[0]==p[-1])
        dash = _svg_dash(layer) if patterned else ""
        self.svg.append(f'<polyline data-layer="{layer}" fill="none" stroke="{LAYERS[layer][3]}" '
                        f'stroke-width="{LAYERS[layer][1]/100}"{dash} points="{_svg_points(pts)}"/>')

    def line(self,a,b,c,d,layer="TABLE",draft=False):
        self.path([(a,b),(c,d)],layer,draft=draft)

    def box(self,x,y,X,Y,layer="FRAME"):
        self.path([(x,y),(X,y),(X,Y),(x,Y),(x,y)],layer)

    def triangle(self, points, layer):
        self.m.add_solid([self.xy(*point) for point in points], dxfattribs={"layer": layer})
        self.svg.append(f'<polygon data-layer="{layer}" fill="{LAYERS[layer][3]}" points="{_svg_points(points)}"/>')

    def text(self,x,y,value,h=3.,layer="NOTES",*,center=False,fit=None,vertical=False,draft=False):
        value=str(value)
        if not value:
            return
        if fit:
            h=min(h, fit/max(_width(value),1))
        if not draft:
            t=self.m.add_text(value,dxfattribs={"height":h*self.f*.85,"rotation":90 if vertical else 0,
                                                "layer":layer,"style":"M3D_CN"})
            t.set_placement(self.xy(x,y),align=TextEntityAlignment.MIDDLE_CENTER if center else TextEntityAlignment.MIDDLE_LEFT)
        anchor="middle" if center else "start"
        svg_y = PAPER_MM[1] - y
        tr=f' transform="rotate(-90 {x} {svg_y})"' if vertical else ""
        self.svg.append(f'<text data-layer="{layer}" x="{x}" y="{svg_y}" dominant-baseline="central" '
                        f'text-anchor="{anchor}"{tr} font-size="{h}" font-family="SimHei,Microsoft YaHei,sans-serif" '
                        f'fill="{LAYERS[layer][3]}">{escape(value)}</text>')

    def circle(self,x,y,r,layer):
        if r<=0:return
        self.m.add_circle(self.xy(x,y),r*self.f,dxfattribs={"layer":layer})
        self.svg.append(f'<circle data-layer="{layer}" cx="{x}" cy="{PAPER_MM[1]-y}" r="{r}" fill="none" '
                        f'stroke="{LAYERS[layer][3]}" stroke-width="{LAYERS[layer][1]/100}"{_svg_dash(layer)}/>')

    def dim(self,p1,p2,offset,*,vertical=False,diameter=False,label=None,tolerance=None):
        axis = int(vertical)
        if p2[axis] <= p1[axis] + 1e-6:
            return
        base = (offset, p1[1]) if vertical else (p1[0], offset)
        d = self.m.add_linear_dim(base=self.xy(*base), p1=self.xy(*p1), p2=self.xy(*p2),
                                 angle=90 if vertical else 0, dimstyle="M3D_MM",
                                 text="%%c<>" if diameter else "<>", dxfattribs={"layer":"DIM"})
        if tolerance is not None:
            lower, upper = tolerance
            # ezdxf 1.4 multiplies the already scaled nominal height by
            # DIMSCALE again when constructing tolerance graphics.
            for name in ("dimtxt", "dimasz", "dimexo", "dimexe", "dimgap"):
                d[name] = d.get(name) * self.f
            d["dimscale"] = 1
            d.set_tolerance(upper, -lower, hfactor=DIM_TOL_HEIGHT/DIM_TEXT_HEIGHT, align=MTextLineAlignment.MIDDLE,
                            dec=6, trailing_zeros=False)
        extension = self._fit_dimension_text(d, p1[axis], p2[axis], offset, vertical)
        renderer = d.render()
        dimension = d.dimension
        self.measurements.append(dimension.get_measurement())
        block = self.doc.blocks[dimension.dxf.geometry]
        if tolerance is not None:
            # The renderer rounds the relative MTEXT height to two decimal
            # places. Keep the block's height consistent with the native style.
            relative_height = rf"\H{DIM_TOL_HEIGHT / DIM_TEXT_HEIGHT:.16g}x;"
            for text in block.query("MTEXT"):
                text.text = re.sub(r"\\H[\d.]+x;", lambda match: relative_height, text.text)
        if extension:
            start, end, direction = extension
            if renderer.arrows_outside:
                start += direction * 2 * DIM_ARROW_SIZE
            if (end - start) * direction > 0:
                a, b = ((offset, start), (offset, end)) if vertical else ((start, offset), (end, offset))
                block.add_line(
                    self.xy(*a), self.xy(*b), dxfattribs={"layer": "DIM", "lineweight": THIN_LINEWEIGHT}
                )

        # Reuse CAD's extension lines, outside arrows and text placement.
        for entity in dimension.virtual_entities():
            kind = entity.dxftype()
            if kind == "LINE":
                self.path([self._paper_point(entity.dxf.start), self._paper_point(entity.dxf.end)],
                          "DIM", draft=True)
            elif kind == "INSERT":
                for arrow in entity.virtual_entities():
                    if arrow.dxftype() == "SOLID":
                        points = _svg_points(self._paper_point(p) for p in arrow.vertices())
                        self.svg.append(f'<polygon data-layer="DIM" fill="{LAYERS["DIM"][3]}" points="{points}"/>')
            elif kind == "MTEXT":
                self._dimension_text(entity, renderer, vertical, diameter, label)

    def _paper_point(self, point):
        return point.x / self.f, point.y / self.f

    def _fit_dimension_text(self, dimension, first, last, offset, vertical):
        renderer = dimension.get_renderer()
        text_width = _width(_dimension_label(renderer)) * DIM_TEXT_HEIGHT
        text_gap = DIM_TEXT_GAP
        tol = renderer.tol
        if tol.has_tolerance:
            height = tol.char_height / self.f
            text_width += max(_width(line) for line in _tolerance_labels(tol)) * height + .4
            if not tol.text:
                text_gap += max(0, (2.1 * height - DIM_TEXT_HEIGHT) / 2)
                dimension["dimgap"] = text_gap * self.f
        if last - first >= text_width + 2:
            return None

        margin = 3
        paper_limit = PAPER_MM[int(vertical)]
        if last + text_width + 2 * margin <= paper_limit or first - text_width - 2 * margin < 0:
            endpoint, direction = last, 1
        else:
            endpoint, direction = first, -1
        position = endpoint + direction * (margin + text_width / 2)
        aside = DIM_TEXT_HEIGHT / 2 + text_gap
        center = (offset - aside, position) if vertical else (position, offset + aside)
        dimension.set_location(self.xy(*center))
        return endpoint, endpoint + direction * (margin + text_width), direction

    def _dimension_text(self, entity, renderer, vertical, diameter, label):
        x, y = self._paper_point(entity.dxf.insert)
        value = _dimension_label(renderer)
        height = entity.dxf.char_height / self.f
        tol = renderer.tol
        if tol.has_tolerance:
            tol_height = tol.char_height / self.f
            deviations = _tolerance_labels(tol)
            nominal_width = _width(value) * height
            tol_width = max(_width(deviation) for deviation in deviations) * tol_height
            spacing = .4
            nominal_shift = (tol_width + spacing) / 2
            tol_shift = (nominal_width + spacing) / 2
            for index, deviation in enumerate(deviations):
                rise = ((len(deviations) - 1) / 2 - index) * tol_height * 1.1
                tx, ty = (x-rise, y+tol_shift) if vertical else (x+tol_shift, y+rise)
                self.text(tx, ty, deviation.strip(), tol_height, "DIM_TOL",
                          center=True, vertical=vertical, draft=True)
            if vertical:
                y -= nominal_shift
            else:
                x -= nominal_shift
        self.anchors.append(dict(x=x, y=PAPER_MM[1]-y, vertical=vertical, diameter=diameter,
                                 label=label or ("直径" if diameter else "长度")))
        self.text(x, y, value, height, "DIM", center=True, vertical=vertical, draft=True)

    def center_cross(self, x, y, left, bottom, right, top):
        """Cross at two long strokes, with a long stroke at each free end."""
        for lower, center, upper, fixed, vertical in (
            (left, x, right, y, False), (bottom, y, top, x, True)
        ):
            def stroke(start, end):
                points = [(fixed, start), (fixed, end)] if vertical else [(start, fixed), (end, fixed)]
                self.path(points, "CENTER", patterned=False)

            long_dash, gap, short_dash, _ = DASH_PATTERN["CENTER"]
            half_dash = long_dash / 2
            short_section = 2 * gap + short_dash
            if min(center - lower, upper - center) < half_dash + short_section + 3:
                stroke(lower, upper)
                continue
            stroke(center - half_dash, center + half_dash)
            for distance, direction in ((center - lower, -1), (upper - center, 1)):
                count = max(1, round((distance - half_dash) / (long_dash + short_section)))
                run = (distance - half_dash) / count - short_section
                start = half_dash
                for index in range(count):
                    dot = start + gap
                    stroke(center + direction * dot, center + direction * (dot + short_dash))
                    dash = start + short_section
                    end = distance if index == count - 1 else dash + run
                    stroke(center + direction * dash, center + direction * end)
                    start = end

    def view(self,view,xy,axes=None):
        for key,layer in (("hidden","HIDDEN"),("hatch","SECTION"),("visible","OUTLINE")):
            for path in view.get(key,[]):
                self.path([xy(u,v) for u,v in path],layer)
        for key,layer in (("circles","OUTLINE"),("hidden_circles","HIDDEN")):
            for u,v,r in view.get(key,[]):
                self.circle(*xy(u,v),r/self.f,layer)
        if axes:
            a,b,c,d=view["bounds"]
            if all(axis is not None for axis in axes):
                x, y = xy(*axes)
                left, bottom = xy(a, b)
                right, top = xy(c, d)
                self.center_cross(x, y, left - 3, bottom - 3, right + 3, top + 3)
            elif axes[0] is not None:
                x,y=xy(axes[0],b)
                self.line(x,y-3,x,xy(axes[0],d)[1]+3,"CENTER")
            elif axes[1] is not None:
                x,y=xy(a,axes[1])
                self.line(x-3,y,xy(c,axes[1])[0]+3,y,"CENTER")

    def save(self,folder):
        path=Path(folder)
        path.mkdir(parents=True,exist_ok=True)
        self.doc.saveas(path/"sheet.dxf")
        (path/"sheet.svg").write_text("".join(self.svg)+"</svg>",encoding="utf8")
        return {"dimensions_mm":self.measurements,"anchors":self.anchors,"entities":len(self.m),"paper_mm":list(PAPER_MM),
                "paper_to_model":self.f,"units":"mm","layers":list(LAYERS)}
