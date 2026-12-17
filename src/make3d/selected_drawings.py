"""Make an ordinary drawing archive for an explicitly selected set of instances."""
import csv
from io import StringIO
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from .fleet_catalog import drawing_inventory, index_html


def select_instances(receipt, nodes):
    """Validate the entire selection before drawing and retain the BOM order."""
    if not isinstance(nodes, list) or not nodes or any(not isinstance(node, str) or not node for node in nodes):
        raise ValueError("请勾选要生成图纸的零件实例。")
    rows = drawing_inventory(receipt)["parts"]
    requested = set(nodes)
    wanted = [row for row in rows if row["name"] in requested]
    if len(wanted) != len(requested):
        raise ValueError("所选零件包含不属于当前装配的实例。")
    return wanted


def export_selection(receipt, folder, parts, *, options=None, progress=None):
    """Publish original three-view DXF and SVG for the selected BOM rows only."""
    from .drawing_views import DrawingProjector
    from .engineering_drawing import drawing

    folder = Path(folder)
    selected = folder / "selected-drawings"
    selected.mkdir(parents=True, exist_ok=True)
    archive = selected / f"selected-{uuid4().hex}.zip"
    pending = archive.with_suffix(".tmp")
    projector = DrawingProjector(receipt)
    listing = []
    total = len(parts)
    try:
        with ZipFile(pending, "w", ZIP_DEFLATED, compresslevel=4) as dest:
            for i, item in enumerate(parts, 1):
                name = item["name"]
                meta, source = drawing(receipt, folder, node=name, projector=projector, options=(options or {}).get(name))
                code = meta["code"]
                if not meta["instance"] or meta["node"] != name or code != item["code"]:
                    raise ValueError("所选零件与生成的图纸不一致。")
                part = {**item, "node": name, "title": meta["options"]["title"]}
                for extension in ("dxf", "svg"):
                    path = f"parts/{code}/{code}.{extension}"
                    dest.write(source / f"sheet.{extension}", path)
                    part[extension] = path
                listing.append(part)
                if progress:
                    progress(i, total)
            table = StringIO(newline="")
            writer = csv.writer(table)
            writer.writerow(["图号", "零件", "总成", "零件族", "设计号", "DXF", "SVG"])
            for part in listing:
                writer.writerow([part[key] for key in ("code", "title", "module", "group", "part_no", "dxf", "svg")])
            dest.writestr("BOM.csv", table.getvalue().encode("utf-8-sig"))
            dest.writestr("index.json", json.dumps(listing, ensure_ascii=False, indent=2))
            dest.writestr("index.html", index_html(listing, packages=False))
        pending.replace(archive)
    finally:
        pending.unlink(missing_ok=True)
    return {"total": total, "file": archive.relative_to(folder).as_posix()}
