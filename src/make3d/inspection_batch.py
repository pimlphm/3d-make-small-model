"""Export one complete, addressable drawing and inspection set per BOM instance."""
from contextlib import ExitStack
from html import escape
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from .engineering_drawing import drawing
from .drawing_views import DrawingProjector
from .inspection import HEADER, csv_bytes, inspect_sheet, rows


def index_html(parts):
    links = []
    for part in parts:
        code = part["code"]
        items = [("svg", "原图"), ("dxf", "DXF"), ("qc_svg", "气泡图"), ("qc_dxf", "气泡 DXF"),
                 ("xlsx", "检验表"), ("step", "STEP")]
        links.append('<tr><td>'+code+'</td><td>'+escape(part["title"])+'</td><td>'+escape(part["node"])+
                     '</td><td>'+str(part["count"])+'</td><td>'+
                     ' '.join(f'<a target="_blank" href="{part[k]}">{v}</a>' for k,v in items if k in part)+'</td></tr>')
    return """<!doctype html><html lang="zh"><meta charset="utf-8"><title>单件图与检验表</title>
<style>body{max-width:1260px;margin:40px auto;font:14px/1.6 "Microsoft YaHei",sans-serif;color:#193343}
h1{font-weight:600}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px;border-bottom:1px solid #dde7ee}
th{background:#eaf3f4;position:sticky;top:0}a{color:#006f77;margin-right:10px;text-decoration:none}a:hover{text-decoration:underline}
input{padding:9px;width:300px;border:1px solid #bfd3db;border-radius:5px;margin:12px 30px 20px 0}tr:hover{background:#f3fafb}</style>
<h1>单件图与检验表</h1>一件一图 · 每张数量 1　|　概念图须经设计与工艺复核　|　检验限值按批准的图样填写
<div><input id="q" placeholder="检索图号、零件名或实体"><a href="BOM.csv">零件清单</a><a href="Review.csv">图纸审查</a>
<a href="Inspection.xlsx">检验汇总表</a><a href="Inspection.csv">CSV</a></div>
<table><thead><tr><th>图号</th><th>名称</th><th>实体</th><th>气泡</th><th>文件</th></tr></thead><tbody>""" + "".join(links) + """
</tbody></table><script>q.oninput=()=>document.querySelectorAll('tbody tr').forEach(
r=>r.hidden=!r.textContent.toLowerCase().includes(q.value.trim().toLowerCase()))</script></html>"""


def pack(receipt, folder, progress=None, options=None):
    """Use current single-piece three-view drawings, including saved inspection snapshots."""
    from .inspection_excel import inspection_workbook
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    projector = DrawingProjector(receipt)
    total = len(projector.parts)
    listing = []
    records = [HEADER]
    reviews = [["图号","实体","图幅","比例","投影","通过的结构检查","原生尺寸","已注偏差","待复核","状态"]]
    bom = [["图号", "实体", "零件名称", "零件组", "数量", "图版", "气泡数", "原图", "气泡图", "检验表", "实体文件"]]
    bundle = folder/"single-parts.zip"
    tmp = bundle.with_suffix("."+uuid4().hex+".tmp")
    try:
        with ExitStack() as ctx:
            dest = ctx.enter_context(ZipFile(tmp, "w", compression=ZIP_DEFLATED, compresslevel=4))
            archive = receipt["files"].get("parts_zip")
            steps = ctx.enter_context(ZipFile(archive)) if archive else None
            for i, name in enumerate(projector.parts, 1):
                sheet, source = drawing(receipt, folder, node=name, projector=projector,
                                        options=(options or {}).get(name))
                state, qc = inspect_sheet(sheet, source, {})
                code = sheet["code"]
                if sheet["qty"] != 1 or sheet["node"] != name or sheet["bom_index"] != i:
                    raise ValueError("单件图与明细表不一致")
                part = dict(code=code, node=name, group=sheet["group"], title=sheet["options"]["title"],
                            qty=1, count=len(state["features"]), revision=source.name, version=state["version"])
                stem = f"parts/{code}/{code}"
                for key, path, ending in (("dxf",source/"sheet.dxf",".dxf"), ("svg",source/"sheet.svg",".svg"),
                                          ("qc_dxf",qc/"balloon.dxf","-QC.dxf"), ("qc_svg",qc/"balloon.svg","-QC.svg"),
                                          ("xlsx",qc/"report.xlsx",".xlsx"), ("csv",qc/"report.csv",".csv"),
                                          ("record",qc/"record.json",".json"),
                                          ("review",source/"drafting.json","-review.json")):
                    part[key] = stem+ending
                    dest.write(path, part[key])
                if steps:
                    part["step"] = stem+".step"
                    dest.writestr(part["step"], steps.read("parts/"+name+".step"))
                flags = sheet["drafting"]
                reviews.append([code,name,flags["paper"],flags["scale"],flags["projection"],
                                sum(c["passed"] for c in flags["checks"]),len(sheet["anchors"]),flags["toleranced"],
                                "、".join(flags["pending"]),"未审定"])
                listing.append(part)
                bom.append([code,name,part["title"],part["group"],1,source.name,part["count"],part["dxf"],
                            part["qc_dxf"],part["xlsx"],part.get("step", "")])
                records.extend(rows(sheet, state))
                if progress:
                    progress(i, total)
            dest.writestr("BOM.csv", csv_bytes(bom))
            dest.writestr("Review.csv", csv_bytes(reviews))
            dest.writestr("Inspection.csv", csv_bytes(records))
            dest.writestr("Inspection.xlsx", inspection_workbook(records))
            dest.writestr("index.json", json.dumps(listing, ensure_ascii=False, indent=1))
            dest.writestr("index.html", index_html(listing))
        tmp.replace(bundle)
    finally:
        tmp.unlink(missing_ok=True)
    return {"total": total, "features": len(records)-1, "file": bundle.name}
