"""Convert a fitted hand-drawn profile into editable 2D and solid CAD."""

import base64
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .cad import MAX_DIMENSION, export_cad
from .profile_geometry import arc_parameters, loop_bounds, validate_profile
from .sketch import prepare_image


_PROFILE_INPUT = "profile-input.png"
_ASSUMPTIONS = [
    "二维轮廓来自单张草图的描线和图元拟合。像素拟合误差反映描线吻合程度。",
    "建模采用单侧等厚拉伸，闭环孔贯穿。图纸内隐藏的槽、台阶、孔深和材料需另行确定。",
]


def profile_dimensions(width_mm, thickness_mm):
    for label, value in (("宽度", width_mm), ("厚度", thickness_mm)):
        if type(value) not in (int, float) or not .01 <= value <= MAX_DIMENSION:
            raise ValueError(f"{label}必须介于 0.01 与 20,000 mm 之间。")
    return float(width_mm), float(thickness_mm)


def _transform_loop(loop, transform, factor):
    return [{"kind": curve["kind"], **{
        key: (value * factor if key == "radius" else transform(value))
        for key, value in curve.items() if key != "kind"}} for curve in loop]


def _constraints(outer, holes):
    results = []
    for i, loop in enumerate([outer, *holes]):
        if loop[0]["kind"] == "circle":
            continue
        for j, curve in enumerate(loop):
            nxt = (j + 1) % len(loop)
            results.append({"kind": "coincident", "loop": i, "entities": [j, nxt], "status": "exact"})
            if curve["kind"] != "line":
                continue
            dx, dy = [b - a for a, b in zip(curve["start"], curve["end"])]
            length = math.hypot(dx, dy)
            for kind, deviation in (("horizontal", abs(dy) / length), ("vertical", abs(dx) / length)):
                if deviation <= .035:
                    results.append({"kind": kind, "loop": i, "entities": [j],
                                    "status": "exact" if deviation <= 1e-8 else "suggested"})
            next_curve = loop[nxt]
            if next_curve["kind"] != "line":
                continue
            ex, ey = [b - a for a, b in zip(next_curve["start"], next_curve["end"])]
            deviation = abs(dx * ex + dy * ey) / (length * math.hypot(ex, ey))
            if deviation <= .035:
                results.append({"kind": "perpendicular", "loop": i, "entities": [j, nxt],
                                "status": "exact" if deviation <= 1e-8 else "suggested"})
    return results


def _write_dxf(target, outer, holes):
    import ezdxf
    from ezdxf import units

    document = ezdxf.new("R2010", units=units.MM)
    document.layers.new("OUTLINE", dxfattribs={"color": 7})
    document.layers.new("THROUGH_HOLES", dxfattribs={"color": 4})
    model = document.modelspace()
    for index, loop in enumerate([outer, *holes]):
        attribs = {"layer": "OUTLINE" if index == 0 else "THROUGH_HOLES"}
        for curve in loop:
            if curve["kind"] == "circle":
                model.add_circle(curve["center"], curve["radius"], dxfattribs=attribs)
            elif curve["kind"] == "arc":
                center, radius, start, end = arc_parameters(curve)
                model.add_arc(center, radius, start, end, dxfattribs=attribs)
            else:
                model.add_line(curve["start"], curve["end"], dxfattribs=attribs)
    document.saveas(target)
    reopened = ezdxf.readfile(target)
    expected = {"line": "LINE", "arc": "ARC", "circle": "CIRCLE"}
    if reopened.units != units.MM or [entity.dxftype() for entity in reopened.modelspace()] != [
        expected[curve["kind"]] for loop in [outer, *holes] for curve in loop
    ] or reopened.audit().has_errors:
        raise ValueError("DXF 回读未通过图元、单位或文件检查。")


def _write_overlay(source, target, profile):
    from PIL import Image, ImageDraw

    with Image.open(source) as image:
        canvas = image.convert("RGB")
    pen = ImageDraw.Draw(canvas)
    for index, loop in enumerate([profile["outer"], *profile["holes"]]):
        color = "#006b5f" if index == 0 else "#175fae"
        for curve in loop:
            if curve["kind"] == "line":
                pen.line([tuple(curve["start"]), tuple(curve["end"])], fill=color, width=2)
            else:
                if curve["kind"] == "circle":
                    (x, y), radius = curve["center"], curve["radius"]
                    pen.ellipse((x - radius, y - radius, x + radius, y + radius), outline=color, width=2)
                else:
                    (x, y), radius, start, end = arc_parameters(curve)
                    pen.arc((x - radius, y - radius, x + radius, y + radius), start, start + (end - start) % 360,
                            fill=color, width=2)
    canvas.save(target)


def _export(source, image, trace, out, *, progress, width=100.0, thickness=8.0,
            scale_basis="concept_default", thickness_basis="concept_default", parent_job=None):
    width, thickness = profile_dimensions(width, thickness)
    xmin, ymin, xmax, ymax = loop_bounds(trace["outer"])
    factor = width / (xmax - xmin)
    convert = lambda point: [round((point[0] - xmin) * factor, 9), round((ymax - point[1]) * factor, 9)]
    outer = _transform_loop(trace["outer"], convert, factor)
    holes = [_transform_loop(loop, convert, factor) for loop in trace["holes"]]
    outer, holes = validate_profile(outer, holes)
    dimensions = {"width_mm": width, "height_mm": (ymax - ymin) * factor, "thickness_mm": thickness,
                  "scale_mm_per_px": factor, "scale_basis": scale_basis, "thickness_basis": thickness_basis}
    assumptions = [*_ASSUMPTIONS,
                   f"宽度 {width:g} mm（{'默认概念尺度' if scale_basis == 'concept_default' else '用户设定'}）。",
                   f"厚度 {thickness:g} mm（{'默认概念值' if thickness_basis == 'concept_default' else '用户设定'}）。"]
    spec = {"name": "hand_drawn_profile", "units": "mm", "assumptions": assumptions,
            "parts": [{"name": "profile_part", "operation": "profile_extrude",
                       "parameters": {"outer": outer, "holes": holes, "height": thickness},
                       "position": [0, 0, 0], "rotation": [0, 0, 0], "color": [.28, .56, .71, 1]}]}
    progress("正在校验真实线段、圆弧和孔，并导出 DXF 与三维 STEP")
    files = export_cad(spec, out / "model", part_steps=True)
    file_input, dxf, overlay, profile_json = [out / name for name in
                                             [_PROFILE_INPUT, "profile.dxf", "profile-overlay.png", "profile.json"]]
    file_input.write_bytes(source.read_bytes())
    _write_dxf(dxf, outer, holes)
    _write_overlay(file_input, overlay, trace)
    report = {"schema_version": 1, "width_px": trace["width_px"], "height_px": trace["height_px"],
              "profile": {"outer": outer, "holes": holes}, "units": "mm", "measurements": dimensions,
              "constraints": _constraints(outer, holes), "fit": trace["fit"], "assumptions": assumptions}
    profile_json.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    receipt_path = out / "sketch-receipt.json"
    result = {"status": "complete", "workflow": "hand_profile", "hand_profile": report,
              "source_profile_px": trace, "spec": spec, "input": str(file_input), "image": image,
              "files": {**files, "profile_dxf": str(dxf), "profile_input": str(file_input),
                        "profile_overlay": str(overlay), "profile_json": str(profile_json)},
              "metrics": {"source": "local-geometric-profile-fit", "interpretation": "按手绘线条拟合的可编辑轮廓与拉伸实体。",
                          "observed_features": [f"识别 {len(outer)} 个外轮廓图元、{len(holes)} 个闭合内孔。"]},
              "receipt": str(receipt_path), "concept_only": True, "weights_updated": False}
    if parent_job is not None:
        result["parent_job"] = parent_job
    receipt_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return result


def try_hand_profile(image_path, out, *, progress=None):
    from .hand_profile import trace_hand_profile

    notify = progress or (lambda message: None)
    encoded, image = prepare_image(image_path, max_side=1400)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    notify("正在拟合手绘轮廓的线段、圆弧和闭合孔")
    with TemporaryDirectory(prefix=".profile-", dir=out) as staging:
        source = Path(staging) / _PROFILE_INPUT
        source.write_bytes(base64.b64decode(encoded))
        trace = trace_hand_profile(source)
        if trace is None:
            return None
        return _export(source, image, trace, out, progress=notify)


def rebuild_hand_profile(parent_dir, out, *, width_mm, thickness_mm, progress=None):
    width, thickness = profile_dimensions(width_mm, thickness_mm)
    parent = json.loads((parent_dir / "sketch-receipt.json").read_bytes())
    previous = parent["hand_profile"]["measurements"]
    return _export(parent_dir / _PROFILE_INPUT, parent["image"], parent["source_profile_px"], Path(out),
                   progress=progress or (lambda message: None), width=width, thickness=thickness,
                   scale_basis="user_entered" if width != previous["width_mm"] else previous["scale_basis"],
                   thickness_basis="user_entered" if thickness != previous["thickness_mm"] else previous["thickness_basis"],
                   parent_job=parent_dir.name)
