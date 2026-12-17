"""Supplement large per-instance drawing books with overall and module views."""
from collections import defaultdict
from html import escape
from pathlib import Path
import json
from .engineering_drawing import _options, make_sheet, drawing


def assembly_book(receipt, folder, projector, progress=None):
    sections=defaultdict(list)
    for row in projector.parts.values():
        if row.get("module"):
            sections[row["module"]].append(row)
    if not sections:
        return []
    entries=[]
    def append(title, rows, meta, path):
        if progress:
            progress(title)
        entries.append(dict(title=title,code=meta["code"],count=len(rows),path=path,
                            section=meta["section"]))
    meta,path=drawing(receipt,folder,projector=projector,section=True)
    append("整机轴向断面",projector.parts,meta,path)
    meta,path=drawing(receipt,folder,projector=projector)
    append("整机总装",projector.parts,meta,path)
    for i,(title,items) in enumerate(sections.items(),1):
        code=f"{projector.fingerprint}-M{i:02d}"
        dest=Path(folder)/"assemblies"/code
        index=dest/"sheet.json"
        if index.is_file():
            meta=json.loads(index.read_bytes())
            if (dest/"sheet.svg").is_file() and (dest/"sheet.dxf").is_file():
                append(title,items,meta,dest)
                continue
        # Project only the selected occurrences in the common assembly coordinate system.
        grouped=defaultdict(list)
        for row in items:
            grouped[row["group"]].append(row)
        key=object()
        projector.groups[key]=items
        try:
            views=projector.project(group=key,section=False)
        finally:
            projector.groups.pop(key)
        opts=_options(dict(title=title,notes=[
            f"本总成共 {len(items)} 件，所属零件组 {len(grouped)} 个。各件图号见装配实例表。",
            "本图用于核对总体位置。各零件尺寸和加工要求见对应单件图。",
            "安装前核对相邻总成的定位面、连接孔和装配间隙。",
            "概念样机，材料、紧固和检验要求按签审后的设计文件执行。"]),receipt,None)
        dest.mkdir(exist_ok=True,parents=True)
        meta=make_sheet(receipt,views,grouped,None,opts,code,dest,projector=projector)
        meta.update(code=code,section=False)
        index.write_text(json.dumps(meta,ensure_ascii=False),encoding="utf8")
        append(title,items,meta,dest)
    return entries


def add_book(archive, entries):
    rows=[]
    for entry in entries:
        code=entry["code"]
        for suffix in ("dxf","svg"):
            archive.write(entry["path"]/("sheet."+suffix),f"Assembly/{code}.{suffix}")
        rows.append(f'<tr><td>{escape(entry["title"])}</td><td>{entry["count"]:,}</td>'
                    f'<td><a href="Assembly/{code}.svg">{code}</a></td>'
                    f'<td><a href="Assembly/{code}.dxf" download>DXF</a></td></tr>')
    page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>整机与总成</title><style>body{margin:3em auto;max-width:860px;padding:0 20px;background:#f7f9fb;color:#152f42;
font:15px/1.5 'Microsoft YaHei',sans-serif}a{color:#006764}h1{font-size:24px}table{border-collapse:collapse;
width:100%;background:white;text-align:left}td,th{padding:10px;border-bottom:1px solid #dde5ea}
th{background:#e7eff1}img{width:100%;margin:14px 0}</style><a href="index.html">返回单件目录</a>
<h1>整机与总成</h1><table><thead><tr><th>图样</th><th>实体数量</th><th>查看图纸</th><th>编辑</th></tr></thead>
<tbody>"""+''.join(rows)+f'</tbody></table><img src="Assembly/{entries[0]["code"]}.svg" alt="整机轴向断面"></html>'
    archive.writestr("Assembly.html",page)
