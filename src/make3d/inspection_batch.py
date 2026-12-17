"""Export one complete, addressable drawing and inspection set per BOM instance."""
from contextlib import ExitStack
from .fleet_catalog import index_html
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import os
import tempfile
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from .engineering_drawing import drawing
from .drawing_views import DrawingProjector
from .inspection import HEADER, csv_bytes, inspect_sheet, rows


_worker = None


def _open_assembly(receipt, scratch, folder):
    global _worker
    _worker = (receipt, DrawingProjector(receipt), Path(scratch), Path(folder))


def _draw_chunk(chunk):
    """Publish whole, finished revisions. Never replace live edits or inspection snapshots."""
    receipt, projector, scratch, folder = _worker
    for name, fields in chunk:
        sheet, src = drawing(receipt, scratch, node=name, projector=projector, options=fields)
        inspect_sheet(sheet, src, {})
        dst = folder / "drawings" / src.name
        try:
            src.rename(dst)
        except OSError:
            if not dst.is_dir():
                raise
    return len(chunk)


def _prepare_batch(receipt, folder, names, options, progress):
    """Spread uncached drawing calculation across workers; zip and reports stay ordered."""
    total = len(names)
    if total < 200:
        return
    directory = folder / "drawings"
    directory.mkdir(exist_ok=True)
    # Already cached jobs are faster to open directly, including any saved measurements.
    if sum(1 for _ in directory.glob("*/sheet.json")) >= total // 2:
        return
    jobs = [(name, (options or {}).get(name)) for name in names]
    chunks = [jobs[i:i+24] for i in range(0,total,24)]
    workers = min(10, max(1,(os.cpu_count() or 2)//2))
    with tempfile.TemporaryDirectory(prefix=".sheets-", dir=folder) as scratch:
        try:
            with ProcessPoolExecutor(workers, initializer=_open_assembly,
                                     initargs=(receipt,scratch,folder)) as pool:
                done = 0
                for n in pool.map(_draw_chunk, chunks):
                    done += n
                    if progress:
                        progress(int(.9*done),total)
        except (BrokenProcessPool, PermissionError):
            # Embedded interpreters may lack a working multiprocessing launcher.
            return


def pack(receipt, folder, progress=None, options=None):
    """Use current single-piece three-view drawings, including saved inspection snapshots."""
    from .inspection_excel import inspection_workbook
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    projector = DrawingProjector(receipt)
    total = len(projector.parts)
    if progress:
        progress(0,total)
    _prepare_batch(receipt,folder,list(projector.parts),options,progress)
    listing = []
    families = Counter()
    modules = Counter()
    designs = Counter()
    details = [["图号","装配序号","总成","零件组","零件名称","几何设计号","装配实例","数量","检验项","单件图","独立实体"]]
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
                item = projector.parts[name]
                module = item.get("module") or "整机"
                design = item.get("part_no") or ""
                part.update(module=module,part_no=design)
                if item.get("kind"):
                    part["blade"] = item["kind"] in ("blade", "vane")
                modules[module] += 1
                families[(module,part["group"],part["title"],design)] += 1
                if design:
                    designs[design] += 1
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
                details.append([code,i,module,part["group"],part["title"],design,name,1,part["count"],
                                part["dxf"],part.get("step","")])
                bom.append([code,name,part["title"],part["group"],1,source.name,part["count"],part["dxf"],
                            part["qc_dxf"],part["xlsx"],part.get("step", "")])
                records.extend(rows(sheet, state))
                if progress:
                    progress(int(.9*total+.1*i) if total>=200 else i, total)
            if len(listing)!=total or len({p["code"] for p in listing})!=total:
                raise ValueError("装配实例与出图记录数量不符")
            dest.writestr("BOM.csv", csv_bytes(bom))
            dest.writestr("Occurrences.csv",csv_bytes(details))
            dest.writestr("Families.csv",csv_bytes([["总成","零件组","名称","几何设计号","装配数量"],
                                                      *[list(k)+[v] for k,v in families.items()]]))
            dest.writestr("Coverage.json",json.dumps(dict(instances=total,drawings=len(listing),
                steps=sum("step" in p for p in listing),families=len({p["group"] for p in listing}),
                designs=len(designs) or None,modules=modules,features=len(records)-1,
                production_release=False),ensure_ascii=False,indent=2))
            dest.writestr("Review.csv", csv_bytes(reviews))
            dest.writestr("Inspection.csv", csv_bytes(records))
            dest.writestr("Inspection.xlsx", inspection_workbook(records))
            dest.writestr("index.json", json.dumps(listing, ensure_ascii=False, indent=1))
            has_modules=bool(len(modules)>1 and all(row.get("module") for row in projector.parts.values()))
            if has_modules:
                from .assembly_book import assembly_book, add_book
                add_book(dest,assembly_book(receipt,folder,projector))
            dest.writestr("index.html", index_html(listing,assemblies=has_modules))
        tmp.replace(bundle)
    finally:
        tmp.unlink(missing_ok=True)
    return {"total": total, "features": len(records)-1, "file": bundle.name}
