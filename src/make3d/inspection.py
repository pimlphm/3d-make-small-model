"""Inspection characteristics tied to one native sheet and its immutable revision."""
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .balloon_sheet import place_balloons, render_balloons
from .drawing_sheet import _width, num
from .drafting import limits

_LOCK = RLock()
HEADER = "图号,实体,零件名称,图版,气泡号,类型,检验特性,单位,公称值,下限,上限,实测值,状态,检具,备注,批次,检验员,记录时间,AI或规则建议,复核提示".split(",")


def _feature(index, kind, label, ax, ay, nominal=None):
    return dict(id=index, kind=kind, label=label, ax=ax, ay=ay, x=None, y=None,
                unit="mm" if nominal is not None else "", nominal=nominal, lower=None, upper=None,
                actual=None, tool="", remark="", status="待核定" if nominal is not None else "待复核")


def characteristics(sheet):
    """Use the actual rendered dimension and note positions, never OCR of the preview."""
    features = []
    for i, (value, anchor) in enumerate(zip(sheet["dimensions_mm"], sheet["anchors"], strict=True), 1):
        f = _feature(i, "dimension", anchor["label"], anchor["x"], anchor["y"], float(num(value)))
        if anchor.get("tolerance"):
            lo, hi = limits(value, anchor["tolerance"])
            f.update(lower=lo, upper=hi, drawing_limits=True, status="待检")
        features.append(f)
    for i, line in enumerate(sheet["options"]["notes"]):
        anchor = sheet.get("note_anchors", [])
        x,y = (anchor[i]["x"], anchor[i]["y"]) if anchor else (26+min(211, 3.65*_width(line)), 251.2+9.8*i)
        features.append(_feature(len(features)+1, "note", line, x, y))
    for cell in sheet.get("table_features", []):
        f = _feature(len(features)+1, "dimension", cell["label"], cell["ax"], cell["ay"], cell["nominal"])
        f.update(unit=cell["unit"], table=True, spacing=cell["spacing"])
        features.append(f)
    return features


def _text(value, limit=80):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"请输入不超过 {limit} 字的单行文本")
    return value.strip()


def _number(value, low=0, high=1e8):
    if type(value) not in (float, int) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"请填写 {low} 到 {high} 之间的有限数值")
    return value


def _apply(f, edit):
    for key in ("tool", "remark"):
        if key in edit:
            f[key] = _text(edit[key], 160 if key == "remark" else 80)
    if "x" in edit or "y" in edit:
        if edit.get("x") is None and edit.get("y") is None:
            f.update(x=None, y=None)
        else:
            f.update(x=_number(edit.get("x"), 5, 415), y=_number(edit.get("y"), 5, 292))
            if math.hypot(f["x"]-f["ax"], f["y"]-f["ay"]) < 5:
                raise ValueError("气泡位置太靠近标注，请向外移动")
    if f["kind"] == "dimension":
        for k in ("lower", "upper", "actual"):
            if k in edit:
                if f.get("drawing_limits") and k in {"lower","upper"} and edit[k] != f[k]:
                    raise ValueError("检验极限与图纸偏差不符，请修改图纸后重新出图")
                f[k] = None if edit[k] is None else _number(edit[k], -3600, 3600) if f["unit"] == "°" else _number(edit[k])
        lo, hi, actual = f["lower"], f["upper"], f["actual"]
        if lo is None or hi is None:
            f["status"] = "待核定"
        elif lo > hi:
            raise ValueError(f"气泡 {f['id']} 的下限不能高于上限")
        elif actual is None:
            f["status"] = "待检"
        else:
            f["status"] = "合格" if lo <= actual <= hi else "不合格"
    elif "verdict" in edit:
        if edit["verdict"] not in ("待复核", "合格", "不合格"):
            raise ValueError("无效的技术要求复核结果")
        f["status"] = edit["verdict"]


def rows(sheet, state):
    review = state.get("review") or {}
    tips = {t["id"]: t for t in review.get("items", [])}
    kinds = {"note": "技术要求", "dimension": "尺寸", "manual": "补标"}
    for f in state["features"]:
        tip = tips.get(f["id"], {})
        yield [sheet["code"], sheet["node"], sheet["options"]["title"], state["revision"], f["id"],
               kinds[f["kind"]], f["label"], f["unit"], f["nominal"], f["lower"], f["upper"], f["actual"],
               f["status"], f["tool"], f["remark"], state.get("lot", ""), state.get("operator", ""),
               state.get("updated", ""), tip.get("tool", ""), tip.get("review", "")]


def csv_bytes(records):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    for record in records:
        writer.writerow(["'"+s if isinstance(s, str) and s.lstrip().startswith(("=", "+", "-", "@")) else s
                         for s in record])
    return buf.getvalue().encode("utf-8-sig")


def _load(root):
    pointer = root / "latest.json"
    return json.loads(pointer.read_bytes()) if pointer.exists() else None


def inspect_sheet(sheet, source, body, *, endpoint=None, model=None):
    """Validate on the server. Commit one snapshot after all its exports succeed."""
    if not sheet.get("instance"):
        raise ValueError("请先选择一个具体零件")
    source = Path(source)
    action = body.get("action", "open")
    root = source/"inspection"
    with _LOCK:
        previous = _load(root)
        if previous and action == "open":
            return previous, root/previous["version"]
    if action not in {"open", "save", "ai"}:
        raise ValueError("未知质检操作")
    state = previous or dict(features=characteristics(sheet), operator="", lot="", revision=source.name,
                             code=sheet["code"], node=sheet["node"], review=None)
    before = state.get("version")
    features = state["features"]
    if action != "open":
        if not before or body.get("version") != before:
            raise ValueError("此图检验记录已更新，请重新打开核对")
        for field in ("operator", "lot"):
            if field in body:
                state[field] = _text(body[field], 64)
        edits = body.get("edits", [])
        if not isinstance(edits, list):
            raise ValueError("无效的气泡数据")
        seen = set()
        for edit in edits:
            i = edit.get("id") if isinstance(edit, dict) else None
            if type(i) is not int or not 1 <= i <= len(features) or i in seen:
                raise ValueError("气泡编号重复或不存在")
            _apply(features[i-1], edit)
            seen.add(i)
        if body.get("add") is not None:
            entry = body["add"]
            if not isinstance(entry, dict) or len(features) >= 80:
                raise ValueError("请检查补标数据，每图上限为 80 项")
            label = _text(entry.get("label"))
            if not label:
                raise ValueError("请填写补标内容")
            ax, ay = _number(entry.get("ax"), 12, 408), _number(entry.get("ay"), 12, 285)
            custom = _feature(len(features)+1, "manual", label, ax, ay)
            custom.update(x=ax+12 if ax < 395 else ax-12, y=ay)
            features.append(custom)
        if action == "ai":
            from .inspection_ai import review_inspection
            state["review"] = review_inspection(sheet, features, endpoint=endpoint, model=model)
        elif state.get("review") and (body.get("add") or any(
                old.get(k) != new.get(k) for old, new in zip(_load(root)["features"], features)
                for k in ("lower", "upper", "actual", "status"))):
            state["review"] = None
        state["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state.update(version=uuid4().hex, features=place_balloons(sheet, features, source))
    with _LOCK:
        current = _load(root)
        if (current or {}).get("version") != before:
            if action == "open":
                return current, root/current["version"]
            raise ValueError("检验记录已有新版本，请重新打开核对")
        out = root/state["version"]
        render_balloons(sheet, state["features"], source, out)
        records = [HEADER, *rows(sheet, state)]
        (out/"report.csv").write_bytes(csv_bytes(records))
        from .inspection_excel import inspection_workbook
        (out/"report.xlsx").write_bytes(inspection_workbook(records))
        payload = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
        (out/"record.json").write_bytes(payload)
        tmp = root/"latest.tmp"
        tmp.write_bytes(payload)
        tmp.replace(root/"latest.json")
        return state, out
