"""Recover one front-facing rotating silhouette and its regular interior features.

All angles are mathematical (counterclockwise in a right-handed XY plane).
A photo does not supply the third dimension, operating handedness, tolerances
or material. Those are deliberately kept separate from measured features.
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


_MAX_SIDE = 1536
_FAMILIES = {"radial_impeller": "正视叶轮", "flange_disk": "法兰盘", "spur_gear": "外齿轮盘"}
_STATIONS = 7
_TAU = math.tau


def _component(encoded):
    with Image.open(BytesIO(base64.b64decode(encoded))) as image:
        gray = np.asarray(image.convert("L"), dtype=float)
    if min(gray.shape) < 136:
        return None
    edge = np.r_[gray[0], gray[-1], gray[:, 0], gray[:, -1]]
    paper = np.median(edge)
    contrast = (paper-gray) * (1 if paper > 126 else -1)
    level = np.percentile(contrast, 99.8)
    if level < 36 or np.percentile(abs(edge-paper), 85) > .24*level:
        return None
    ink = contrast > .44*level
    if not .001 <= ink.mean() < .77:
        return None
    labels, count = ndimage.label(ndimage.binary_closing(ink), np.ones((3, 3)))
    if not count:
        return None
    amounts = np.bincount(labels.ravel())[1:]
    main = labels == int(amounts.argmax()+1)
    filled = ndimage.binary_fill_holes(main)
    bounds = ndimage.find_objects(filled, max_label=1)[0]
    h, w = (s.stop-s.start for s in bounds)
    if min(h, w) < 136 or not .74 < h/w < 1.35 or np.sum(ink & filled) < .78*ink.sum():
        return None
    body = ndimage.binary_opening(filled[bounds], np.ones((3, 3)))
    if body.mean() < .14:
        return None
    wire = main.sum() < .25*body.sum()
    half = 0.
    if wire:
        dist = ndimage.distance_transform_edt(main[bounds])
        peak = dist[(dist > 0) & (dist == ndimage.maximum_filter(dist, size=5))]
        half = max(0., float(np.median(peak))-.5)
    return body, ink[bounds], [bounds[1].start, bounds[0].start], half


def _hole_fit(body, ink, center, root, half):
    """Check each enclosed region against a circle or a keyed circular shaft bore."""
    cy, cx = center
    labels, _ = ndimage.label(body & ~ink)
    bore, key, holes = 0., None, []
    for index, box in enumerate(ndimage.find_objects(labels), start=1):
        if min(b.stop-b.start for b in box) < max(5, .024*root):
            continue
        y, x = np.nonzero(labels[box] == index)
        if len(y) < max(18, .0005*root**2):
            continue
        x, y = x+box[1].start-cx, cy-(y+box[0].start)
        avgx, avgy = float(x.mean()), float(y.mean())
        size = math.sqrt(len(y)/math.pi)
        offset = math.hypot(avgx, avgy)
        if offset > 1.05*root or size > .91*root:
            continue
        if offset < .16*size and labels[round(cy), round(cx)] == index:
            a = np.mod(np.arctan2(y, x), _TAU)
            radial = np.hypot(x, y)
            ray = np.zeros(max(36, round(4*size)))
            np.maximum.at(ray, np.floor(a*len(ray)/_TAU).astype(int), radial)
            r = float(np.median(ray)+.6)
            if not .03*root <= r < .88*root or np.percentile(abs(ray-r), 72) > max(2., .051*r):
                return None
            bore = r+half
            notch = radial > r+max(1.8, .055*r)
            if np.sum(notch) > max(6, .005*len(x)):
                angle = float(np.angle(np.mean(np.exp(1j*a[notch]))))
                axial = x*math.cos(angle)+y*math.sin(angle)
                lateral = y*math.cos(angle)-x*math.sin(angle)
                depth = float(axial.max()+.5+half)
                width = float(np.ptp(lateral[notch])+1+2*half)
                if not (1.055*bore < depth < min(1.8*bore, .95*root)
                        and .12*bore < width < 1.16*bore and np.all(axial[notch] > .73*r)):
                    return None
                key = {"angle_deg": math.degrees(angle), "width_px": width, "end_radius_px": depth}
        elif .015*root < size < .39*root and offset+size+half < .985*root:
            if np.percentile(np.hypot(x-avgx, y-avgy), 99) > 1.12*size+.65:
                return None
            holes.append([avgx, avgy, size+half])
        elif size > .04*root:
            return None
    if holes:
        if not 3 <= len(holes) <= 15:
            return None
        x, y, radii = np.array(holes).T
        offsets = np.hypot(x, y)
        angles = np.sort(np.arctan2(y, x))
        gaps = np.diff(np.r_[angles, angles[0]+_TAU])
        if (np.ptp(offsets) > max(2., .055*offsets.mean())
                or np.ptp(radii) > max(2., .2*radii.mean())
                or np.max(abs(gaps-_TAU/len(gaps))) > .11*_TAU/len(gaps)
                or offsets.min()-radii.max() < (key["end_radius_px"] if key else bore)+2
                or offsets.min()*math.sin(gaps.min()/2) < radii.max()+1):
            return None
        # Fit a regular bolt circle by the circular mean, retaining the measured phase.
        phase = float(np.angle(np.exp(1j*angles*len(angles)).mean())/len(angles))
        holes = [[float(offsets.mean()*math.cos(a)), float(offsets.mean()*math.sin(a)), float(radii.mean())]
                 for a in phase+np.arange(len(angles))*_TAU/len(angles)]
    return bore, key, holes


def _periodic(samples, radii, root, tip, half):
    """Measure period, phase, and projected chord by circular Fourier analysis."""
    t = (radii-root)/(tip-root)
    band = (t > .055) & (t < .90)
    if band.sum() < 5:
        return None
    signals = samples[band].astype(float)
    filled = signals.mean(axis=1)
    freq = np.fft.rfft(signals, axis=1)/signals.shape[1]
    power = np.mean(abs(freq[:, 1:33])**2, axis=0)
    n = int(power.argmax()+1)
    mismatch = abs(signals-np.roll(signals, round(signals.shape[1]/n), axis=1)).mean()
    if (n < 3 or mismatch > min(.107, .47*np.mean(filled*(1-filled)))
            or np.median(abs(freq[:, n])) < .069 or np.percentile(filled, 85) > .91):
        return None
    phase = np.unwrap(-np.angle(freq[:, n]))/n
    # One connected arc per sector: a single angular interval has a known
    # first harmonic. Reject alternating sectors, struts or mixed blade rows.
    purity = abs(freq[:, n])*math.pi/np.maximum(.01, np.sin(math.pi*filled))
    if np.median(purity) < .91 or np.ptp(phase) > math.radians(110):
        return None
    fraction = filled-half*n/(math.pi*radii[band])
    gear = root > .665*tip
    if gear and (n < 8 or np.ptp(phase)*n > .42 or np.median(fraction) < .21):
        return None
    if not gear and not .115 < root/tip < .63:
        return None
    def fit(values):
        law = []
        for q in np.linspace(0, 1, _STATIONS):
            local = abs(t[band]-np.clip(q, .12, .82)) < .092
            law.append(np.polyval(np.polyfit(t[band][local], values[local], 1), q))
        return np.array(law)
    if gear:
        # Coarse axial sampling may provide fewer than seven tooth stations.
        start, end = np.polyval(np.polyfit(t[band], fraction, 1), [0., 1.])
        if not (.14 < end <= start+.06 and .2 < start < .94):
            return None
        angles = [float(math.degrees(np.median(phase)))]
        widths = [float(start*360/n), float(end*360/n)]
    else:
        if (tip-root < 28 or np.min(filled) < .032 or np.any(fraction < .023)
                or np.max(abs(np.diff(phase)))*n > 1.5):
            return None
        sweep = fit(phase)
        span = fit(fraction)
        if (not np.all(np.isfinite(sweep)) or not np.all((span > .026) & (span < .94))
                or np.max(abs(np.diff(sweep))) > .44 or np.max(abs(np.diff(span))) > .32):
            return None
        angles = np.degrees(sweep).tolist()
        widths = (span*360/n).tolist()
    return {"family": "spur_gear" if gear else "radial_impeller", "repeat_count": n,
            "sweep_deg": angles[-1]-angles[0], "centerline_deg": angles, "sector_width_deg": widths,
            "period_mismatch": float(mismatch)}


def trace_radial_profile(image_path):
    """Return None if the silhouette is not an unambiguous, isolated end view."""
    encoded, image = prepare_image(image_path, max_side=_MAX_SIDE)
    region = _component(encoded)
    if not region:
        return None
    body, ink, offset, half = region
    center = cy, cx = ndimage.center_of_mass(body)
    if not body[round(cy), round(cx)]:
        return None
    y, x = np.nonzero(body & ~ndimage.binary_erosion(body))
    dist = np.hypot(x-cx, y-cy)
    tip = float(np.percentile(dist, 99.4)+.45)
    if dist.max() > 1.035*tip:
        return None
    radii = np.linspace(1., tip, max(200, round(tip*1.5)))
    angles = np.arange(1152)*(_TAU/1152)
    samples = ndimage.map_coordinates(body.astype(np.uint8),
        [cy-radii[:, None]*np.sin(angles), cx+radii[:, None]*np.cos(angles)], order=0, mode="grid-constant")
    fraction = samples.mean(axis=1)
    root = float(radii[np.argmax(fraction < .937)]) if np.any(fraction < .937) else tip
    if root > .977*tip:
        root = tip
        result = {"family": "flange_disk", "repeat_count": 0, "sweep_deg": 0.,
                  "centerline_deg": [], "sector_width_deg": []}
    else:
        result = _periodic(samples, radii, root, tip, half)
        if not result:
            return None
    features = _hole_fit(body, ink, center, root-half, half)
    if not features:
        return None
    bore, key, holes = features
    if result["family"] == "flange_disk" and not (holes or key):
        return None
    if result["family"] == "spur_gear" and (not (bore or holes) or (result["repeat_count"] > 24 and len(holes)+int(bool(bore))+int(bool(key)) > 16)):
        return None
    if result["family"] == "radial_impeller" and not (bore or holes or abs(result["sweep_deg"]) >= 6):
        return None
    return {**result, "source_image_sha256": image["original_sha256"],
            "center_xy_px": [float(cx+offset[0]), float(cy+offset[1])],
            "radius_px": tip-half, "root_radius_px": root-half,
            "bore_radius_px": bore, "keyway": key, "bolt_holes_px": holes}


def build_polar_blade(cq, p):
    """Loft periodic, cylindrical sections; trim both ends to coaxial interfaces."""
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    hub, tip = p["root_radius"], p["tip_radius"]
    span = tip-hub
    builder = BRepOffsetAPI_ThruSections(True, False)
    builder.SetMaxDegree(3)
    builder.CheckCompatibility(False)
    # A planar wire at each *sacrificial* end closes the temporary loft.
    # Intermediate wires at cylindrical radii preserve the traced arc length.
    for i in range(-1, _STATIONS+1):
        index = max(0, min(_STATIONS-1, i))
        t = index/(_STATIONS-1)
        theta = math.radians(p["centerline_deg"][index])
        width = math.radians(p["sector_width_deg"][index])/2
        r = hub+t*span
        pitch = math.tan(math.radians(32-17*t))
        chord = 2*math.sin(width)*r
        points = []
        for j in range(32):
            a = _TAU*j/32
            u = math.cos(a)
            beta = u*width
            x, y = r*math.cos(beta), r*math.sin(beta)
            if i < 0:
                x = hub*math.cos(width)-min(.10*span, .21*hub)
            elif i >= _STATIONS:
                x = tip+.11*span
            # Rounded leading edge, varying thickness and cambered mid-surface.
            half = (.063-.036*t)*chord*(1-.30*u)*math.sin(a)
            z = y*pitch+(.059-.026*t)*chord*(1-u*u)+half
            points.append(cq.Vector(x*math.cos(theta)-y*math.sin(theta),
                                    x*math.sin(theta)+y*math.cos(theta), z))
        edge = cq.Edge.makeSpline(points, periodic=True, parameters=[k/32 for k in range(33)], tol=1e-7)
        builder.AddWire(cq.Wire.assembleEdges([edge]).wrapped)
    builder.Build()
    shape = cq.Solid(builder.Shape())
    if not shape.isValid() or len(shape.Solids()) != 1:
        raise ValueError("叶片放样未闭合，请检查正视轮廓。")
    def clip(radius):
        # Put the cylinder seam diametrically opposite the first blade.
        return cq.Solid.makeCylinder(radius, 4*tip, cq.Vector(0, 0, -2*tip)).rotate((0, 0, 0), (0, 0, 1), 180)
    shape = shape.intersect(clip(tip)).cut(clip(hub)).clean()
    if not shape.isValid() or len(shape.Solids()) != 1:
        raise ValueError("叶根与叶尖的圆柱修剪未通过实体校验。")
    return shape.Solids()[0]


def _xy(radius, deg):
    return [radius*math.cos(math.radians(deg)), radius*math.sin(math.radians(deg))]


def _circle(r, x=0., y=0.):
    return [{"kind": "circle", "center": [x, y], "radius": r}]


def _line(a, b):
    return {"kind": "line", "start": a, "end": b}


def _outline(p, root, tip):
    if p["family"] != "spur_gear":
        return _circle(root)
    # A tooth is fitted at the root and tip independently. The two flanks
    # interpolate the measured envelope; they are not involute specifications.
    pitch = 360/p["repeat_count"]
    alpha = p["centerline_deg"][0]
    da, db = [a/2 for a in p["sector_width_deg"]]
    loop = []
    for i in range(p["repeat_count"]):
        a = alpha+i*pitch
        b = _xy(root, a-da)
        if i:
            loop[-1]["end"] = b
        l, r, c = _xy(tip, a-db), _xy(tip, a+db), _xy(root, a+da)
        loop.extend((_line(b, l), {"kind": "arc", "start": l, "mid": _xy(tip, a), "end": r},
                     _line(r, c), {"kind": "arc", "start": c, "mid": _xy(root, a+pitch/2)}))
    loop[-1]["end"] = loop[0]["start"]
    return loop


def _openings(p, scale):
    holes = [_circle(r*scale, x*scale, y*scale) for x, y, r in p["bolt_holes_px"]]
    bore, key = p["bore_radius_px"]*scale, p["keyway"]
    if key:
        half = key["width_px"]*scale/2
        end = key["end_radius_px"]*scale
        a = math.radians(key["angle_deg"])
        def turn(x, y):
            return [x*math.cos(a)-y*math.sin(a), x*math.sin(a)+y*math.cos(a)]
        start = math.sqrt(bore**2-half**2)
        u, v, w, z = turn(start, half), turn(start, -half), turn(end, -half), turn(end, half)
        holes.append([{"kind": "arc", "start": u, "mid": turn(-bore, 0), "end": v},
                      _line(v, w), _line(w, z), _line(z, u)])
    elif bore:
        holes.append(_circle(bore))
    return holes


def _many_teeth(outer, p, scale, height):
    # Profile curves have a 96-edge budget; 25–32 teeth use straight chords.
    cuts = []
    def add(op, params, xyz, angle=0.):
        cuts.append({"operation": op, "parameters": params, "position": xyz, "rotation": [0., 0., angle]})
    bore = p["bore_radius_px"]
    for x, y, r in [*p["bolt_holes_px"], (0., 0., bore)]:
        if r:
            add("cylinder", {"radius": r*scale, "height": height+2}, [x*scale, y*scale, -1])
    if key := p["keyway"]:
        end = key["end_radius_px"]*scale
        add("box", {"size": [end, key["width_px"]*scale, height+2]},
            [*_xy(end/2, key["angle_deg"]), height/2], key["angle_deg"])
    return {"height": height, "polygon": [edge["start"] for edge in outer]}, cuts


def compile_radial_profile(profile, *, outer_diameter_mm=None):
    p = profile
    nominal = outer_diameter_mm is None
    diameter = 300. if nominal else float(outer_diameter_mm)
    if not math.isfinite(diameter) or not 5 <= diameter <= 10000:
        raise ValueError("外径超出 5–10000 mm 范围。")
    family, n = p["family"], p["repeat_count"]
    fan = family == "radial_impeller"
    gear = family == "spur_gear"
    scale = diameter/(2*p["radius_px"])
    hub = p["root_radius_px"]*scale
    bore = p["bore_radius_px"]*scale
    width = p["sector_width_deg"]
    if fan:
        height = max(.12*diameter, 1.66*hub*math.sin(math.radians(width[0]/2)))
    else:
        height = diameter*(.10 if gear else .074)
    dims = {"length": height, "outer_diameter": diameter, "shaft_diameter": 2*hub if fan else 2*bore,
            "port_diameter": None, "bore_diameter": 2*bore}
    if fan:
        dims["hub_diameter"] = 2*hub
    if gear:
        dims["root_diameter"] = 2*hub
    if p["bolt_holes_px"]:
        x, y, r = p["bolt_holes_px"][0]
        dims.update({"bolt_circle_diameter": 2*scale*math.hypot(x, y), "bolt_diameter": 2*scale*r})
    if key := p["keyway"]:
        dims.update({"keyway_width": key["width_px"]*scale, "keyway_depth": key["end_radius_px"]*scale-bore})
    counts = {"impeller_blades": n if fan else 0, "gear_teeth": n if gear else 0,
              "bolt_holes": len(p["bolt_holes_px"])}
    notes = [f"从正视轮廓拟合{_FAMILIES[family]}，轴向厚度、材料和公差需复核。",
             "无比例标注，外径暂定 300 mm。" if nominal else f"按给定外径 {diameter:g} mm 等比定标。"]
    observations = []
    if fan:
        notes.append("叶片弯掠与弦宽取自图像。截面厚度、扭角及拱度由模板补全，转向未标定。")
        observations.append(f"叶片 {n} 片，叶根到叶尖投影偏转 {p['sweep_deg']:+.1f}°（逆时针为正）。")
    elif gear:
        notes.append("齿顶与齿根按投影拟合，齿侧是近似直线。模数、压力角及齿形需另行设计。")
        observations.append(f"外齿 {n} 齿。")
    if bore:
        observations.append("中心孔带键槽。" if key else "中心圆孔。")
    if counts["bolt_holes"]:
        observations.append(f"均布孔 {counts['bolt_holes']} 个。")
    layout = _Layout(dims)
    color = [.41, .49, .57, 1.]
    if fan and not (key or counts["bolt_holes"]):
        if bore:
            layout.tube("main_shaft", "空心轮毂", hub, bore, 0, height, color, rotating=True)
        else:
            layout.add("main_shaft", "轮毂", "cylinder", {"radius": hub, "height": height}, 0, color, rotating=True)
    else:
        outer, holes = _outline(p, hub, diameter/2), _openings(p, scale)
        name, label = ("main_shaft", "轮毂") if fan else (family+"_body", _FAMILIES[family])
        if len(outer) <= 96:
            params = {"height": height, "outer": outer, "holes": holes}
            layout.add(name, label, "profile_extrude", params, 0, color, rotating=True)
        else:
            params, cuts = _many_teeth(outer, p, scale, height)
            layout.add(name, label, "extrude", params, 0, color, rotating=True, cuts=cuts)
    if fan:
        params = {"count": n, "root_radius": hub, "tip_radius": diameter/2,
                  "centerline_deg": p["centerline_deg"], "sector_width_deg": width}
        layout.add("impeller_blades", "弯掠叶片", "radial_blade_row", params, height/2,
                   [.72, .78, .83, 1.], rotating=True)
    spec = validate_cad({"name": family, "units": "mm", "parts": layout.parts, "assumptions": notes})
    origins = {k: ("silhouette" if v else "not_applicable") for k, v in dims.items()}
    origins.update({"length": "template", "outer_diameter": "template" if nominal else "specified"})
    machine = {"schema_version": 1, "family": family, "family_label": _FAMILIES[family],
               "dimensions_mm": dims, "counts": counts, "components": layout.components,
               "parameter_basis": {"dimensions_mm": origins, "counts": {
                   k: "silhouette" if v else "not_applicable" for k, v in counts.items()}},
               "observations": observations, "assumptions": notes, "engineering_design_verified": False,
               "scale_status": "nominal-unscaled" if nominal else "specified-diameter",
               "source_image_sha256": p["source_image_sha256"], "mm_per_px": scale, "radial_profile": p}
    return spec, machine


def _check_parts(parts, p):
    expected = p["repeat_count"]+1 if p["family"] == "radial_impeller" else 1
    if len(parts) != expected:
        raise ValueError("正视图零件数量不一致。")
    report = {"solids_verified": len(parts), "repeat_count": p["repeat_count"],
              "bolt_holes": len(p["bolt_holes_px"]), "has_keyway": bool(p["keyway"])}
    if len(parts) > 1:
        # Every neighbouring pair is congruent by rotation around the Z axis.
        blade = parts[1].shape
        for other, label in [(parts[0].shape, "hub"), (parts[2].shape, "neighbour")]:
            intersection = blade.intersect(other)
            overlap = sum(s.Volume() for s in intersection.Solids())
            report[f"{label}_interference_mm3"] = overlap
            if overlap > 1e-6*blade.Volume():
                raise ValueError("叶片间隙校验未通过。")
        gap = blade.distance(parts[0].shape)
        report["blade_root_gap_mm"] = gap
        if gap > .001:
            raise ValueError("叶片与轮毂未接触。")
    return report


def _overlay(source, path, p):
    with Image.open(source) as image:
        page = image.convert("RGB")
    draw = ImageDraw.Draw(page, "RGBA")
    cx, cy = p["center_xy_px"]
    root, tip = p["root_radius_px"], p["radius_px"]
    green, orange = (30, 174, 134, 230), (253, 131, 37, 230)
    def point(xy):
        return cx+xy[0], cy-xy[1]
    def circle(x, y, r, color):
        draw.ellipse([point([x-r, y+r]), point([x+r, y-r])], outline=color, width=2)
    circle(0, 0, root, green)
    for x, y, r in p["bolt_holes_px"]:
        circle(x, y, r, orange)
    if p["bore_radius_px"]:
        circle(0, 0, p["bore_radius_px"], orange)
        if p["keyway"]:
            loop = _openings(p, 1.)[-1]
            draw.line([point(c["start"]) for c in [*loop[1:], loop[0]]], fill=orange, width=2)
    n = p["repeat_count"]
    for i in range(n):
        if p["family"] == "spur_gear":
            angle = p["centerline_deg"][0]+360*i/n
            a, b = [w/2 for w in p["sector_width_deg"]]
            border = [_xy(root, angle-a), _xy(tip, angle-b), _xy(tip, angle+b), _xy(root, angle+a)]
        else:
            border = []
            for j, (a, width) in enumerate(zip(p["centerline_deg"], p["sector_width_deg"])):
                radius = root+(tip-root)*j/(_STATIONS-1)
                border.insert(0, _xy(radius, a+width/2+360*i/n))
                border.append(_xy(radius, a-width/2+360*i/n))
        draw.line([point(xy) for xy in border], fill=green, width=2)
    page.save(path, format="PNG")


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def build_radial_sketch(image_path, out, *, profile=None, progress=None, outer_diameter_mm=None):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if profile is None:
        profile = trace_radial_profile(image_path)
    if profile is None:
        raise ValueError("没有检测到清晰的径向重复轮廓。")
    encoded, image = prepare_image(image_path, max_side=_MAX_SIDE)
    if image["original_sha256"] != profile["source_image_sha256"]:
        raise ValueError("输入图已经变化，请重新提取正视轮廓。")
    source = out/"machine-input.png"
    source.write_bytes(base64.b64decode(encoded))
    try:
        spec, machine = compile_radial_profile(profile, outer_diameter_mm=outer_diameter_mm)
        if progress:
            progress(f"按正视轮廓生成{machine['family_label']}")
        files = export_cad(spec, out/"model", part_steps=True,
                           parts_validator=lambda parts: _check_parts(parts, profile))
        validation = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
        machine["geometry_verification"] = validation["assembly_geometry"]
        recipe, report, receipt = out/"machine-recipe.json", out/"machine-report.json", out/"sketch-receipt.json"
        overlay = out/"profile-overlay.png"
        _overlay(source, overlay, profile)
        _write(recipe, {"family": profile["family"], "profile": profile, "outer_diameter_mm": outer_diameter_mm})
        _write(report, machine)
        result = {"status": "complete", "workflow": "rotating_machine", "input": str(source),
                  "image": image, "machine": machine, "spec": spec, "receipt": str(receipt),
                  "files": {**files, "machine_input": str(source), "machine_recipe": str(recipe),
                            "machine_report": str(report), "profile_overlay": str(overlay)},
                  "concept_only": True, "weights_updated": False,
                  "metrics": {"source": "local-radial-profile", "interpretation": machine["assumptions"][0],
                              "observed_features": machine["observations"]}}
        _write(receipt, result)
        return result
    except Exception as error:
        _write(out/"sketch-failure.json", {"status": "failed", "workflow": "rotating_machine",
                                          "error": str(error), "image": image})
        raise
