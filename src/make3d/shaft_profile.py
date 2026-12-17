"""Fit a stepped surface of revolution to one orthographic shaft silhouette.

Only opt in for a long, coaxial, bilateral outline with distinct plateaus and
two exposed ends. Absence of a match always leaves other CAD routes available.
"""
import base64
from io import BytesIO
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from .cad import export_cad, validate_cad
from .rotating_machines import _Layout
from .sketch import prepare_image


_NOMINAL_LENGTH_MM = 600.0
_MAX_SIDE = 1536
_MAX_SECTIONS = 61


def _silhouette(encoded):
    """Take one dominant closed component, dropping text and thin leaders."""
    with Image.open(BytesIO(base64.b64decode(encoded))) as image:
        gray = np.asarray(image.convert("L"))
    if max(gray.shape) < 100 or min(gray.shape) < 24:
        return None
    edge = np.r_[gray[0], gray[-1], gray[:, 0], gray[:, -1]]
    paper = float(np.median(edge))
    contrast = (paper - gray.astype(float)) * (1 if paper > 126 else -1)
    level = np.percentile(contrast, 99.8)
    if level < 36 or np.percentile(abs(edge - paper), 80) > .24 * level:
        return None
    ink = contrast > .44 * level
    if not .001 <= ink.mean() < .67:
        return None
    # Pad before closing so an end face at a crop edge is never eroded.
    labels, count = ndimage.label(ndimage.binary_closing(np.pad(ink, 3)), np.ones((3, 3)))
    if count == 0:
        return None
    amounts = np.bincount(labels.ravel())[1:]
    largest = int(amounts.argmax())
    if amounts[largest] < .48 * amounts.sum() or amounts[largest] < 160:
        return None
    main = labels == largest + 1
    filled = ndimage.binary_fill_holes(main)
    side = 5 if max(gray.shape) >= 500 else 3
    # Eliminate e.g. a chain centreline extending beyond a shaft end.
    body = ndimage.binary_opening(filled, np.ones((side, side)))
    if body.sum() < .84 * filled.sum():
        return None
    bounds = ndimage.find_objects(body, max_label=1)[0]
    crop_xy = np.array([bounds[1].start-3, bounds[0].start-3])
    return body[bounds], np.pad(ink, 3)[bounds], crop_xy


def _spans(body):
    first = body.argmax(axis=0)
    last = len(body) - body[::-1].argmax(axis=0)
    return last - first, (first + last) / 2


def _straighten(body, ink):
    """Allow a few degrees of scan tilt; preserve section order after transpose."""
    if not np.all(body.any(axis=0)):
        return None
    _, centers = _spans(body)
    x = np.arange(len(centers))
    slope, intercept = np.polyfit(x, centers, 1)
    residual = abs(centers - (intercept + slope * x))
    # Oblique scans cause mixed pixels across large diameter jumps. Exclude
    # these transitions before estimating the angle a second time.
    inliers = residual <= max(2., np.percentile(residual, 75))
    slope, _ = np.polyfit(x[inliers], centers[inliers], 1)
    tilt = math.degrees(math.atan(slope))
    if abs(tilt) > 7 or np.percentile(residual, 90) > max(2.5, .006*len(centers)):
        return None
    origin, rotation = np.zeros(2), np.eye(2)
    if abs(slope)*len(centers) > 1.75:
        old_center = np.array(body.shape[::-1])/2
        body = ndimage.binary_opening(ndimage.rotate(body, tilt, order=0), np.ones((3, 3)))
        ink = ndimage.rotate(ink, tilt, order=0)
        bounds = ndimage.find_objects(body, max_label=1)[0]
        if bounds is None:
            return None
        # Invert the scan deskew for the source-image projection.
        cs, sn = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
        rotation = np.array([[cs, -sn], [sn, cs]])
        corner = np.array([bounds[1].start, bounds[0].start])
        origin = old_center + rotation @ (corner - np.array(body.shape[::-1])/2)
        body, ink = body[bounds], ink[bounds]
    return body, ink, float(tilt), origin, rotation


def _stroke_width(body, ink):
    """Estimate pen width from radial end runs. Reject holes and interior sketches."""
    coverage = (body & ink).sum() / body.sum()
    if coverage >= .94:
        if np.count_nonzero(body & ~ink) > max(16, .006*body.sum()):
            return None
        return 0.
    if coverage > .56:
        return None
    # The length of the ink run at each silhouette edge is the difference
    # between the first paper pixel inside and the outside edge.
    gap = body & ~ink
    valid = gap.any(axis=0)
    if valid.mean() < .67:
        return None
    runs = [((g.argmax(axis=0) - b.argmax(axis=0))[valid]) for b, g in
            ((body, gap), (body[::-1], gap[::-1]))]
    stroke = float(np.median(np.concatenate(runs)))
    if not .5 <= stroke <= min(16, .035*body.shape[1]):
        return None
    return stroke


def _plateaus(diameter):
    """Detect paired step edges; robustly fit each flat run between jumps."""
    size = len(diameter)
    smoothed = ndimage.median_filter(diameter, size=3)
    # A resampled end face can be incomplete in its outermost pixel columns.
    smoothed[:2] = smoothed[2]
    smoothed[-2:] = smoothed[-3]
    threshold = max(3., .004*size)
    # Compare across three pixels so a soft antialiased edge remains visible.
    candidates = np.flatnonzero(abs(smoothed[3:] - smoothed[:-3]) >= threshold)
    clusters = np.split(candidates, np.flatnonzero(np.diff(candidates) > 2) + 1)
    if not 2 <= len(clusters) < _MAX_SECTIONS:
        return None
    locations = [0]
    for cluster in clusters:
        if len(cluster) > max(9, .02*size):
            return None
        lo, hi = int(cluster[0]), int(cluster[-1]+3)
        delta = smoothed[hi] - smoothed[lo]
        if abs(delta) < threshold:
            continue
        # Use the 50% crossing rather than the widest pixel in a rounded corner.
        middle = (smoothed[hi] + smoothed[lo]) * .5
        at = np.flatnonzero((smoothed[lo:hi+1] - middle)*np.sign(delta) >= 0)
        locations.append(lo + int(at[0]))
    locations.append(size)
    if len(locations) < 4 or min(np.diff(locations)) < max(4, size*.005):
        return None
    levels = np.array([np.median(diameter[a:b]) for a, b in zip(locations, locations[1:])])
    if np.any(abs(np.diff(levels)) < threshold):
        return None
    # Snap equal-width journals to a common dimension despite scan quantisation.
    for value in np.unique(levels):
        similar = abs(levels - value) <= min(.6*threshold, 2.5)
        if np.any(similar):
            levels[similar] = np.median(levels[similar])
    fitted = np.repeat(levels, np.diff(locations))
    errors = abs(diameter - fitted)
    if (np.percentile(errors, 90) > max(2.5, size*.004)
            or errors.sum() > .038*fitted.sum() or np.any(np.diff(levels) == 0)):
        return None
    return np.array(locations), levels, float(errors.mean())


def _interior_marks(body, ink, stroke, center, locations):
    """Enclosed detail such as bolt holes is evidence against a bare shaft."""
    if not stroke:
        return False
    margin = math.ceil(stroke) + 2
    interior = ink & ndimage.binary_erosion(body, iterations=margin)
    interior[np.abs(np.arange(len(body))+.5-center) < margin] = False
    # Cross-lines at diameter transitions are legitimate end faces.
    for x in locations[1:-1]:
        interior[:, x-margin:x+margin+1] = False
    if interior.sum() < 10:
        return False
    labels, _ = ndimage.label(interior, np.ones((3, 3)))
    for rows, cols in ndimage.find_objects(labels):
        if min(rows.stop - rows.start, cols.stop - cols.start) > margin:
            return True
    return False


def _fit(body, ink, crop_xy):
    vertical = body.shape[0] > body.shape[1]
    if vertical:
        body, ink = body.T, ink.T
    if body.shape[1] < 90 or body.shape[1] < 1.22 * body.shape[0]:
        return None
    aligned = _straighten(body, ink)
    if aligned is None:
        return None
    body, ink, tilt, origin, rotation = aligned
    span, centers = _spans(body)
    center = np.median(centers)
    symmetry = abs(centers - center)
    if (np.percentile(symmetry, 95) > max(2, .004*len(centers))
            or (span - body.sum(axis=0)).sum() > .012*body.sum()):
        return None
    stroke = _stroke_width(body, ink)
    if stroke is None:
        return None
    fitted = _plateaus(span - stroke)
    if fitted is None:
        return None
    locations, diameters, error = fitted
    if _interior_marks(body, ink, stroke, center, locations):
        return None
    # A drawn edge occupies nonzero width. Correct the measured outside
    # envelope to the centre of the pen stroke on each advancing/receding edge.
    z = locations + .5*stroke*np.sign(np.diff(np.r_[0., diameters, 0.]))
    z -= z[0]
    lengths = np.diff(z)
    length = float(z[-1])
    small, large = float(min(diameters)), float(max(diameters))
    if (small < max(6, .012*length) or small > .24*length or large < 1.26*small
            or max(diameters[0], diameters[-1]) > .87*large or large > .83*length
            or min(lengths) < 3 or min(lengths[0], lengths[-1]) < .032*length
            or max(diameters[0], diameters[-1]) > 2.6*small):
        return None
    segments = []
    for i, diameter in enumerate(diameters):
        # A tall, axially short local maximum between two lands is a disc.
        disk = (0 < i < len(diameters)-1 and diameter >= 1.75*max(diameters[i-1], diameters[i+1])
                and lengths[i] <= min(.72*diameter, .3*length))
        role = "journal" if diameter == small else "disk" if disk else "step"
        segments.append({"start_px": float(z[i]), "end_px": float(z[i+1]),
                         "diameter_px": float(diameter), "role": role})
    start = origin + rotation @ np.array([stroke / 2, center])
    if vertical:
        start, rotation = start[::-1], rotation[::-1]
    return {"orientation": "vertical" if vertical else "horizontal", "tilt_deg": tilt,
            "axis_start_xy_px": (start + crop_xy - .5).tolist(), "axis_direction_xy": rotation[:, 0].tolist(),
            "length_px": length, "stroke_width_px": stroke, "sections": segments,
            "diameter_mean_abs_error_px": error, "axis_p95_error_px": float(np.percentile(symmetry, 95))}


def trace_shaft_profile(image_path):
    """Return a pixel recipe or None. Units refer to the bounded orientation-corrected PNG."""
    encoded, image = prepare_image(image_path, max_side=_MAX_SIDE)
    silhouette = _silhouette(encoded)
    profile = _fit(*silhouette) if silhouette is not None else None
    if profile is not None:
        profile.update(source_image_sha256=image["original_sha256"], image_size_px=image["model_dimensions"])
    return profile


def compile_shaft_profile(profile, *, overall_length_mm=None):
    """Revolve the measured lands. Decompose them into one shaft + non-overlapping annuli."""
    explicit = overall_length_mm is not None
    length = overall_length_mm if explicit else _NOMINAL_LENGTH_MM
    if type(length) not in (float, int) or not 1 <= length <= 20000:
        raise ValueError("轴向全长须在 1 至 20000 mm 范围内。")
    vector = profile.get("source_format") == "DXF"
    scale = 1 if vector else length / profile["length_px"]
    sections = profile["sections"]
    diameters = [s["diameter_mm" if vector else "diameter_px"] * scale for s in sections]
    dimensions = {"length": length, "outer_diameter": max(diameters), "shaft_diameter": min(diameters),
                  "port_diameter": None}
    layout = _Layout(dimensions)
    layout.add("main_shaft", "贯通基轴", "cylinder", {"radius": layout.shaft, "height": length},
               0, [.42, .48, .55, 1], rotating=True)
    stations = []
    disks = steps = 0
    for index, (s, diameter) in enumerate(zip(sections, diameters), 1):
        start = s["start_mm" if vector else "start_px"] * scale
        end = s["end_mm" if vector else "end_px"] * scale
        groups = ["main_shaft"]
        if s["role"] != "journal":
            if s["role"] == "disk":
                disks += 1
                name, label, color = f"rotor_disk_{disks:02d}", f"第 {disks} 道轮盘", [.65, .49, .29, 1]
            else:
                steps += 1
                name, label, color = f"shaft_step_{steps:02d}", f"第 {steps} 段轴肩", [.53, .59, .65, 1]
            layout.tube(name, label, diameter/2, layout.shaft, start, end-start, color, rotating=True)
            groups.append(name)
        stations.append({"index": index, "role": s["role"], "start_mm": start, "end_mm": end,
                         "station_mm": (start+end)/2, "diameter_mm": diameter, "components": groups})
    family, label = ("disc_rotor", "轴盘转子") if disks else ("stepped_shaft", "阶梯轴")
    orientation = "上至下" if profile["orientation"] == "vertical" else "左至右"
    observations = [f"沿图中主轴从{orientation}提取 {len(stations)} 段共轴等径轮廓，辨出 {disks} 道盘形突起。"]
    if not vector:
        observations.append(f"轴线偏差的 95 分位值 {profile['axis_p95_error_px']:.2f} 像素，平均直径拟合误差 {profile['diameter_mean_abs_error_px']:.2f} 像素。")
    assumptions = [(f"按指定全长 {length:g} mm 定标，其余直径和轴向位置按轮廓比例换算。" if explicit else
                    f"比例草模采用 {length:g} mm 假定全长，按图形比例换算各段尺寸。图中文字和实际尺寸未经核实。"),
                   "按单一正投影视图和实心圆截面回转，忽略不可见的内孔、键槽、倒角及配合细节。",
                   "轴肩和轮盘采用基轴外的环段分件表达。盘形突起依据相邻轴径和宽度推断，实际装配分界待核对。"]
    if vector:
        observations.append(f"DXF 模型空间单位为 {profile['drawing_unit']}，轴长 {length:g} mm，最大外径 {max(diameters):g} mm。")
        assumptions[0] = "按 DXF 模型空间坐标及图纸单位直接读取轴段尺寸，假定图形按实际尺寸绘制。"
    spec = validate_cad({"name": f"{'Disc_Rotor' if disks else 'Stepped_Shaft'}_{len(stations)}_Sections",
                         "units": "mm", "parts": layout.parts, "assumptions": assumptions})
    machine = {"schema_version": 1, "family": family, "family_label": label,
               "dimensions_mm": dimensions, "counts": {"shaft_sections": len(stations), "rotor_disks": disks},
               "parameter_basis": {"dimensions_mm": {"length": "specified" if explicit else "template",
                   "outer_diameter": "silhouette", "shaft_diameter": "silhouette", "port_diameter": "not_applicable"},
                   "counts": {"shaft_sections": "silhouette", "rotor_disks": "inferred"}},
               "scale_status": "specified-length" if explicit else "nominal-unscaled",
               "mm_per_px": scale, "stations": stations, "components": layout.components,
               "observations": observations, "assumptions": assumptions, "engineering_design_verified": False}
    if vector:
        machine["scale_status"] = "dxf-units"
        machine["parameter_basis"]["dimensions_mm"].update(length="dxf", outer_diameter="dxf", shaft_diameter="dxf")
        machine["parameter_basis"]["counts"]["shaft_sections"] = "dxf"
        machine.pop("mm_per_px")
        machine["drawing_unit"] = profile["drawing_unit"]
        machine["mm_per_drawing_unit"] = profile["mm_per_drawing_unit"]
    return spec, machine


def _check_parts(built, stations):
    """Check the B-rep extents and integrated volume against the measured profile."""
    by_name = {part.name: part.shape for part in built}
    length = stations[-1]["end_mm"]
    base = min(s["diameter_mm"] for s in stations)
    expected = {"main_shaft": (0., length, base)}
    volume = 0.
    for section in stations:
        a, b, d = section["start_mm"], section["end_mm"], section["diameter_mm"]
        if len(section["components"]) > 1:
            expected[section["components"][-1]] = (a, b, d)
        volume += math.pi/4 * d**2 * (b-a)
    if set(expected) != set(by_name):
        raise ValueError("轴段实体清单与轮廓记录不一致。")
    for name, (start, end, d) in expected.items():
        box = by_name[name].BoundingBox()
        if not np.allclose([box.xmin, box.xmax, box.ymin, box.ymax, box.zmin, box.zmax],
                           [-d/2, d/2, -d/2, d/2, start, end], rtol=1.e-8, atol=1.e-5):
            raise ValueError("轴盘零件包围盒与轮廓记录不一致。")
    actual = sum(shape.Volume() for shape in by_name.values())
    if not math.isclose(volume, actual, rel_tol=1.e-7):
        raise ValueError("轴盘总体积与逐段回转体积不一致。")
    return {"sections_verified": len(stations), "solids_verified": len(by_name),
            "revolved_volume_mm3": volume, "brep_volume_mm3": actual}


def _write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def _overlay(source, output, profile, machine):
    """Project the generated section dimensions back into the source image."""
    origin = np.array(profile["axis_start_xy_px"])
    axis = np.array(profile["axis_direction_xy"])
    radial = np.array([-axis[1], axis[0]])

    def point(z, radius=0):
        xy = origin + (axis*z + radial*radius) / profile.get("preview_mm_per_px", machine.get("mm_per_px"))
        return tuple(np.rint(xy).astype(int).tolist())

    with Image.open(source) as drawing:
        page = drawing.convert("RGB")
    draw = ImageDraw.Draw(page, "RGBA")
    draw.line([point(0), point(machine["dimensions_mm"]["length"])], fill=(0, 121, 240, 235), width=2)
    for s in machine["stations"]:
        a, b, r = s["start_mm"], s["end_mm"], s["diameter_mm"]/2
        rgb = (242, 120, 24) if s["role"] == "disk" else (0, 181, 138)
        draw.polygon([point(a, r), point(b, r), point(b, -r), point(a, -r)],
                     fill=(*rgb, 36), outline=(*rgb, 225), width=2)
    page.save(output, format="PNG")


def build_shaft_sketch(image_path, out, *, profile=None, progress=None, overall_length_mm=None,
                       bare_shaft=False):
    """Build the same receipt and checked STEP/GLB/part archive used by other rotating machines."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if profile is None:
        profile = trace_shaft_profile(image_path)
    if profile is None:
        raise ValueError("没有找到可确认的共轴阶梯轮廓。")
    encoded, image = prepare_image(image_path, max_side=_MAX_SIDE)
    if profile["source_image_sha256"] != image["original_sha256"]:
        raise ValueError("草图已变化，请重新提取轴段。")
    schematic = out / "machine-input.png"
    schematic.write_bytes(base64.b64decode(encoded))
    return _export_shaft(schematic, image, out, profile, progress, overall_length_mm, bare_shaft=bare_shaft)


def _validate_assembly(parts, machine, measured):
    # The source contour describes only the original shaft and disks.
    audit = _check_parts([p for p in parts if p.group in measured], machine["stations"])
    if machine.get("load_paths"):
        from .load_path import audit_routes
        from .solid_connections import verify_connections
        # The radial envelope is verified on the exact axial profile in
        # shaft_support. Check the resulting solids for overlaps, isolated
        # stator parts, unintended rotor contacts and all roller tangencies.
        components = machine["components"]
        if len(parts) != sum(c["count"] for c in components):
            raise ValueError("支承装配实体清单不完整。")
        audit["connections"] = verify_connections(parts, components)
        audit["rotating_solids"] = sum(c["count"] for c in components if c["role"] == "rotating")
        audit["stationary_solids"] = len(parts) - audit["rotating_solids"]
        audit["load_paths"] = audit_routes(parts, machine["load_paths"])
    return audit


def _export_shaft(schematic, image, out, profile, progress, overall_length_mm, *, bare_shaft=False):
    vector = profile.get("source_format") == "DXF"
    try:
        spec, machine = compile_shaft_profile(profile, overall_length_mm=overall_length_mm)
        machine["bare_shaft"] = bool(bare_shaft)
        measured = {p["name"] for p in spec["parts"]}
        if not bare_shaft:
            from .shaft_support import add_stationary_frame
            spec = add_stationary_frame(spec, machine)
        if progress:
            extra = "，校核两端支承和机匣" if machine.get("load_paths") else ""
            progress(f"正在生成{machine['family_label']}的 {len(machine['stations'])} 段回转轮廓{extra}")
        files = export_cad(spec, out / "model", part_steps=True,
                           parts_validator=lambda parts: _validate_assembly(parts, machine, measured))
        validation = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
        machine["geometry_verification"] = validation["assembly_geometry"]
        if machine.get("load_paths"):
            # Also recover the audited interfaces when a checked CAD snapshot is reused.
            machine["load_paths"] = machine["geometry_verification"]["load_paths"]
        machine["source_dxf_sha256" if vector else "source_image_sha256"] = image["original_sha256"]
        recipe, report, receipt = out/"machine-recipe.json", out/"machine-report.json", out/"sketch-receipt.json"
        overlay = out/"profile-overlay.png"
        _overlay(schematic, overlay, profile, machine)
        _write(recipe, {"family": machine["family"], "profile": profile,
                        "overall_length_mm": overall_length_mm, "bare_shaft": bare_shaft})
        _write(report, machine)
        result = {"status": "complete", "workflow": "rotating_machine", "input": str(schematic),
                  "image": image, "machine": machine, "spec": spec, "receipt": str(receipt),
                  "files": {**files, "machine_input": str(schematic), "machine_recipe": str(recipe),
                            "machine_report": str(report), "profile_overlay": str(overlay)},
                  "concept_only": True, "weights_updated": False,
                  "metrics": {"source": "local-shaft-dxf" if vector else "local-orthographic-shaft-profile",
                              "interpretation": machine["assumptions"][0],
                              "observed_features": machine["observations"]}}
        _write(receipt, result)
        return result
    except Exception as error:
        _write(out/"sketch-failure.json", {"status": "failed", "workflow": "rotating_machine",
                                          "error": str(error), "image": image})
        raise
