"""Bounded local fallback from a raster sketch to editable profile solids.

Test for end faces and projected edges before treating marks as planar.
Keep explicit holes and ambiguous outlines in their source plane. Record
the inferred depth assumptions and leave drawings to the part selector.
"""
from dataclasses import dataclass, field
import hashlib
import io
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

from .cad import export_cad, validate_cad
from .hand_profile import _boundary, _circle, _knot_indices, _resample
from .sketch import MAX_IMAGE_BYTES
from .volume_sketch import infer_volume

_MAX_SIDE = 896
_MAX_SOLIDS = 12  # Also the solid-hex8 solver's assembly budget.
_MAX_COMPONENTS = 64


def _load(path):
    source = Path(path)
    if not 0 < source.stat().st_size <= MAX_IMAGE_BYTES:
        raise ValueError("输入图像大小超出范围。")
    data = source.read_bytes()
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in {"PNG", "JPEG", "BMP", "TIFF", "WEBP"}:
            raise ValueError("不支持的草图格式。")
        if min(image.size) < 16 or image.width * image.height > 20_000_000:
            raise ValueError("草图最短边应至少 16 像素，总像素数不超过两千万。")
        image = ImageOps.exif_transpose(image)
        original = list(image.size)
        image.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
        if "A" in image.getbands() or "transparency" in image.info:
            layer = image.convert("RGBA")
            ink = np.asarray(layer)
            opaque = ink[:, :, 3] >= 128
            tone = "white"
            if opaque.any() and not opaque.all() and np.mean(ink[:, :, :3], where=opaque[..., None]) > 160:
                tone = "black"
            image = Image.alpha_composite(Image.new("RGBA", image.size, tone), layer)
        rgb = image.convert("RGB")
    info = dict(original_sha256=hashlib.sha256(data).hexdigest(), original_bytes=len(data),
                original_dimensions=original, model_dimensions=list(rgb.size))
    return rgb, info


def _threshold(signal):
    """Otsu's between-group variance, with a floor for quantization noise."""
    hist = np.bincount(np.clip(signal, 0, 255).astype(np.uint8).ravel(), minlength=256)
    count = hist.cumsum().astype(float)
    mass = (hist*np.arange(len(hist))).cumsum()
    variance = (mass[-1]*count - mass*count[-1])**2 / np.maximum(1, count*(count[-1]-count))
    return max(4, int(variance.argmax()))


def _foreground(image):
    rgb = np.asarray(image, np.float32)
    h, w = rgb.shape[:2]
    border = max(1, min(h, w)//30)
    left, right = (np.median(b.reshape(-1, 3), axis=0) for b in (rgb[:, :border], rgb[:, -border:]))
    top, bottom = (np.median(b.reshape(-1, 3), axis=0) for b in (rgb[:border], rgb[-border:]))
    # Estimate a low-frequency illumination plane from opposing margins.
    # RGB differences also recover light ink and isoluminant coloured ink.
    slope_x = (right-left)/(w-border)
    slope_y = (bottom-top)/(h-border)
    center = np.median([left, right, top, bottom], axis=0)
    residual = rgb-center
    residual -= (np.arange(w, dtype=np.float32)-(w-1)*.5)[:, None]*slope_x
    residual -= (np.arange(h, dtype=np.float32)-(h-1)*.5)[:, None, None]*slope_y
    magnitude = np.abs(residual)
    signal = np.maximum(np.maximum(magnitude[:, :, 0], magnitude[:, :, 1]), magnitude[:, :, 2])
    if np.max(signal) < 5:
        return None
    ink = signal > _threshold(signal)
    margins = np.r_[ink[0], ink[-1], ink[:, 0], ink[:, -1]]
    if margins.mean() > .4 or ink.mean() > .88:
        # Cropped photographs and diagrams touching the page edge may not
        # have a common background. Pick local transitions in that case.
        diff = rgb-ndimage.uniform_filter(rgb, (11, 11, 1))
        signal = np.abs(diff).max(axis=2)
        ink = signal > _threshold(signal)
    count = ink.sum()
    if count < max(8, ink.size*.00010):
        return None
    # A noisy blank camera frame has independent foreground speckles. Test
    # neighbour correlation before closing gaps can merge them into a slab.
    neighbours = (np.count_nonzero(ink[1:] & ink[:-1]) +
                  np.count_nonzero(ink[:, 1:] & ink[:, :-1]) +
                  np.count_nonzero(ink[1:, 1:] & ink[:-1, :-1]) +
                  np.count_nonzero(ink[1:, :-1] & ink[:-1, 1:]))
    density = count / ink.size
    if neighbours/(4*count) - density < .065*(1-density):
        return None
    # In a shaded photograph a bright opening may differ from the paper
    # as much as the darker stock does. Keep both sides if independent.
    if density > .07:
        light = ink & (residual[:, :, 1] > 0)
        minority = light if light.sum() < .5*count else ink & ~light
        if 0 < minority.sum() < .2*count:
            stock = ink & ~minority
            ink &= ~(ndimage.binary_fill_holes(stock) & minority)
    if ndimage.binary_erosion(ink).sum() < ink.sum()*.03:
        ink = ndimage.maximum_filter(ink, 3)
    return ink


def _close(mask, radius):
    # Separable rectangular dilations/erosions are linear in pixel count,
    # independent of the size of the gap to bridge.
    size = 2*radius+1
    return ndimage.minimum_filter(ndimage.maximum_filter(mask, size), size)


def _islands(mask, limit, minimum):
    labels, n = ndimage.label(mask)
    counts = np.bincount(labels.ravel(), minlength=n+1)
    bounds = ndimage.find_objects(labels)
    ids = np.flatnonzero(counts[1:] >= minimum)+1
    for i in ids[np.argsort(-counts[ids], kind="stable")[:limit]]:
        rows, cols = bounds[i-1]
        yield (cols.start, rows.start), labels[rows, cols] == i


def _cross(a, b):
    return a[..., 0]*b[..., 1] - a[..., 1]*b[..., 0]


def _intersects(a, b, *, same=False):
    a1, b1 = np.roll(a, -1, axis=0), np.roll(b, -1, axis=0)
    # Reject by bounding box first so collinear disjoint edges stay separate.
    candidate = (np.maximum(a, a1)[:, None] >= np.minimum(b, b1)).all(axis=2)
    candidate &= (np.maximum(b, b1) >= np.minimum(a, a1)[:, None]).all(axis=2)
    if same:
        candidate = np.triu(candidate, 2)
        candidate[0, -1] = False
    i, j = np.nonzero(candidate)
    if not len(i):
        return False
    u, v = a1[i]-a[i], b1[j]-b[j]
    hit_a = _cross(u, b[j]-a[i])*_cross(u, b1[j]-a[i]) <= 0
    hit_b = _cross(v, a[i]-b[j])*_cross(v, a1[i]-b[j]) <= 0
    return bool((hit_a & hit_b).any())


@dataclass
class _Loop:
    points: np.ndarray
    circle: tuple | None = None

    def __post_init__(self):
        self.lo, self.hi = self.points.min(axis=0), self.points.max(axis=0)
        self.area = .5*abs(_cross(self.points, np.roll(self.points, 1, axis=0)).sum())

    def contains(self, other):
        if (self.lo >= other.lo).any() or (self.hi <= other.hi).any():
            return False
        a = self.points
        b = np.roll(a, -1, axis=0)
        p = other.points[0]
        crosses = ((a[:, 1]>p[1]) != (b[:, 1]>p[1]))
        right = (_cross(b-a, p-a)>0) == (b[:, 1]>a[:, 1])
        return bool((crosses & right).sum()%2) and not _intersects(a, other.points)

    def disjoint(self, other):
        if (self.lo > other.hi).any() or (self.hi < other.lo).any():
            return True
        return not (_intersects(self.points, other.points) or self.contains(other) or other.contains(self))

    def curves(self, center, scale):
        if self.circle:
            p, r = self.circle
            return [dict(kind="circle", center=np.round((p-center)*scale, 7).tolist(),
                         radius=round(float(r*scale[0]), 7))]
        xy = np.round((self.points-center)*scale, 7).tolist()
        return [dict(kind="line", start=p, end=q) for p, q in zip(xy, xy[1:] + xy[:1])]


def _trace(mask, origin, *, edge=False):
    contour = _boundary(np.pad(mask, 1))
    if contour is None or len(contour) < 6:
        return None
    contour = contour+np.asarray(origin)-1
    points, _ = _resample(contour)
    diameter = float(np.ptp(contour, axis=0).max())
    if not edge:
        fitted = _circle(points, max(1.35, min(3.5, diameter*.048)))
        if fitted is not None:
            c = np.asarray(fitted[0][0]["center"])
            r = fitted[0][0]["radius"]
            theta = np.arange(96)*(2*np.pi/96)
            return _Loop(c + r*np.c_[np.cos(theta), np.sin(theta)], (c, r))
    # Integer-edged boxes remain four lines even with a heavy pen.
    if not edge:
        lo, hi = contour.min(axis=0), contour.max(axis=0)
        if np.prod(hi-lo)*.995 <= mask.sum():
            x, y = lo
            u, v = hi
            return _Loop(np.array([[x, y], [u, y], [u, v], [x, v]]))
    # Closed Douglas-Peucker with a seam on an extremum. Back off the
    # simplification when a tight re-entrant corner would intersect itself.
    pts = np.vstack([contour, contour[0]])
    tol = max(.9, diameter*(.0025 if edge else .004))
    for factor in (1., .55, 1.6, 2.4, 3.2, 3.8, 4., 6., 8., 16., 20.):
        knots = _knot_indices(pts, max(.65, tol*factor))
        if not knots or not 4 <= len(knots) <= 57:
            continue
        poly = pts[knots[:-1]]
        if not _intersects(poly, poly, same=True):
            loop = _Loop(poly)
            if loop.area > 2:
                return loop
    return None


@dataclass
class _Feature:
    loop: _Loop
    kind: str
    repaired: bool = False
    children: list = field(default_factory=list)


def _component(origin, mask):
    size = max(mask.shape)
    pad = max(3, round(size*.068))+1
    origin = np.array(origin)-pad
    ink = np.pad(mask, pad)
    filled = ndimage.binary_fill_holes(ink)
    repaired = False
    sparse = mask.mean() < .55
    if sparse and filled.sum() < 1.45*ink.sum() and size >= 24:
        # Do not close a wide gap by inventing a chord. Preserve a genuinely
        # open stroke as a thin strip if a local seal fails.
        closed = _close(ink, pad-1)
        patch = ndimage.binary_fill_holes(closed)
        if patch.sum() > 1.65*closed.sum() and patch.sum() > filled.sum()*1.55:
            ink, filled = closed, patch
            repaired = True
    area = filled.sum()
    void = filled & ~ink
    outline = void.sum() > .35*area and sparse
    edge = not outline and area < size**2*.15 and (sparse or min(mask.shape) < size*.055)
    if outline:
        # Use the middle of the trace, rather than expanding the part by
        # the full pencil width. Keep interior dividers as possible ribs.
        distance = ndimage.distance_transform_cdt(filled, metric="chessboard")
        rim = filled & (ndimage.distance_transform_cdt(~void, metric="chessboard") <= distance)
    else:
        rim = filled
    loop = _trace(rim, origin, edge=edge)
    if loop is None and outline:
        # Mid-stroke erosion can split crossing pen strokes.
        loop = _trace(filled, origin)
    if loop is None:
        for radius in (1, 3, 6):
            grown = ndimage.maximum_filter(filled, size=2*radius+1)
            loop = _trace(ndimage.binary_fill_holes(grown), origin)
            if loop:
                repaired = True
                break
        if loop is None:
            return
    body = _Feature(loop, "strip" if edge else "profile", repaired)
    if outline and not repaired:
        width = max(1., float(ink.sum() / max(1, np.count_nonzero(filled & ~ndimage.binary_erosion(filled)))))
        details = ink & (distance > width*1.4)
        for offset, region in _islands(details, 4, max(15, round(area*.003))):
            if max(region.shape) < size*.16:
                continue
            rib = _trace(ndimage.binary_fill_holes(region), origin+offset, edge=True)
            if rib and loop.contains(rib):
                body.children.append(_Feature(rib, "rib"))
    elif not outline:
        for offset, region in _islands(void, 16, max(9, round(area*.0004))):
            hole = _trace(ndimage.binary_fill_holes(region), origin+offset)
            if hole and loop.contains(hole):
                body.children.append(_Feature(hole, "void"))
    return body

def _features(ink):
    h, w = ink.shape
    # Pad before closing so edge-touching parts retain their extent.
    r = min(5, max(1, round(max(h, w)*.005)))
    joined = _close(np.pad(ink, r+1), r)[r+1:-r-1, r+1:-r-1]
    minimum = max(8, round(ink.size*.00009))
    items = []
    for point, region in _islands(joined, _MAX_COMPONENTS, minimum):
        if max(region.shape) < max(5, max(h, w)*.008):
            continue
        item = _component(point, region)
        if item:
            items.append(item)
    if not items:
        return []
    items.sort(key=lambda e: -e.loop.area)
    roots = []
    for i, item in enumerate(items):
        parent = next((p for p in reversed(items[:i]) if p.loop.contains(item.loop)), None)
        if parent is not None:
            parent.children.append(item)
        elif all(p.loop.disjoint(item.loop) for p in roots):
            roots.append(item)
    # Retain separate substantial parts. Suppress specks and page labels.
    main = roots[0].loop
    return [item for item in roots if item.loop.area >= main.area*.015
            or np.max(item.loop.hi-item.loop.lo) > np.max(main.hi-main.lo)*.3]


def _construct(items):
    bodies = items[:_MAX_SOLIDS]
    lower = np.min([item.loop.lo for item in bodies], axis=0)
    upper = np.max([item.loop.hi for item in bodies], axis=0)
    anchor = (upper+lower)*.5
    scale = np.array([100., -100.])/np.max(upper-lower)
    parts, overlay = [], []
    roles = {"profile": 0, "strip": 0, "boss": 0, "rib": 0}
    stats = {"repaired": 0, "holes": 0, "omitted": len(items)-len(bodies)}

    def add(kind, loop, holes, z, height):
        roles[kind] += 1
        stats["holes"] += len(holes)
        center = (loop.hi+loop.lo)*.5
        params = {"outer": loop.curves(center, scale),
                  "holes": [h.curves(center, scale) for h in holes], "height": height}
        parts.append(dict(name=f"{kind}_{roles[kind]:02}", operation="profile_extrude",
                          position=[*np.round((center-anchor)*scale, 7).tolist(), z],
                          rotation=[0, 0, 0], parameters=params,
                          color=[.31, .52, .65, 1.] if z == 0 else [.85, .59, .31, 1.]))
        overlay.append((loop, "outline" if z == 0 else "detail"))
        overlay.extend((h, "hole") for h in holes)

    details = []
    for body in bodies:
        stats["repaired"] += int(body.repaired)
        holes, used = [], []
        n = 1 if body.loop.circle else len(body.loop.points)
        for child in sorted(body.children, key=lambda f: -f.loop.area):
            if len(holes) >= 16 or not all(sibling.disjoint(child.loop) for sibling in used):
                stats["omitted"] += 1
                continue
            used.append(child.loop)
            if child.kind in {"strip", "rib"}:
                details.append(("rib", child.loop, [], 8., 1.5))
                continue
            # A nested pair is interpreted as a raised annular land over a
            # through opening. Both levels use the very same inner contour.
            core = [p.loop for p in child.children if p.kind in {"profile", "void"}]
            hole = core[0] if len(core) == 1 else child.loop
            count = 1 if hole.circle else len(hole.points)
            if n+count > 256:
                stats["omitted"] += 1
                continue
            n += count
            holes.append(hole)
            if hole is not child.loop:
                details.append(("boss", child.loop, [hole], 8., 3.))
        add(body.kind, body.loop, holes, 0., 8.)
    for feature in details:
        if len(parts) >= _MAX_SOLIDS:
            stats["omitted"] += 1
        else:
            add(*feature)
    assumptions = ["按输入平面轮廓生成概念实体。未标尺寸按总长边 100 mm、主体厚度 8 mm 估算。",
                   "独立外形按图上相对位置放置。轮廓内闭环推为通孔，深度、不可见结构和实际装配关系需核实。"]
    if roles["strip"]:
        assumptions.append("无法可靠闭合的笔画保留为带状实体。")
    if stats["repaired"]:
        assumptions.append("已根据相邻笔迹推测并封闭局部缺口。")
    if roles["boss"] or roles["rib"]:
        assumptions.append("内嵌双环推为 3 mm 凸台和通孔，内部分隔线推为 1.5 mm 浅凸筋。")
    if stats["omitted"]:
        assumptions.append("小特征、相交轮廓或超出几何预算的区域有简化，请对照原图复核。")
    spec = validate_cad(dict(name="sketch_relief", units="mm", assumptions=assumptions, parts=parts))
    return spec, overlay, dict(**roles, **stats, volume_mode="planar", mm_per_px=float(scale[0]))


def _infer(image, *, volume_only=False):
    ink = _foreground(image)
    if ink is None:
        return None
    volume = infer_volume(ink)
    if volume:
        overlay = [(_Loop(volume.outline), "outline")]
        overlay.extend((_Loop(np.asarray(line)), "detail") for line in volume.lines)
        return volume.spec, overlay, volume.evidence
    if volume_only:
        return None
    features = _features(ink)
    return _construct(features) if features else None


def infer_universal_sketch(image_path):
    """Return an editable CAD recipe or None for a drawing without usable marks."""
    result = _infer(_load(image_path)[0])
    return result[0] if result else None


def try_universal_sketch(image_path, out, *, progress=None, volume_only=False):
    """Produce validated 3D solids and a source overlay. Drawings stay on demand."""
    from PIL import ImageDraw

    started = perf_counter()
    notify = progress or (lambda message: None)
    notify("正在识别端面、空间棱线与轮廓")
    image, info = _load(image_path)
    result = _infer(image, volume_only=volume_only)
    if not result:
        return None
    spec, overlay, stats = result
    traced = perf_counter()
    notify("生成轮廓实体并检验 STEP 和三维网格")
    folder = Path(out).resolve()
    folder.mkdir(exist_ok=True, parents=True)
    files = export_cad(spec, folder / "model", part_steps=True)
    original = folder / "profile-input.png"
    review = folder / "profile-overlay.png"
    image.save(original)
    pen = ImageDraw.Draw(image)
    colors = {"outline": "#00937d", "hole": "#1776ec", "detail": "#e4801e"}
    for loop, role in overlay:
        coords = list(map(tuple, loop.points))
        pen.line(coords + [coords[0]], fill=colors[role], width=2)
    image.save(review)
    files.update(profile_input=str(original), profile_overlay=str(review))
    target = folder / "sketch-receipt.json"
    if stats["volume_mode"] == "planar":
        source = "local-mask-profile-fit"
        interpretation = "按输入轮廓和内线推测深度，生成可编辑的概念实体。"
        features = [f"主体 {stats['profile']+stats['strip']} 件，凸台 {stats['boss']} 件，凸筋 {stats['rib']} 件。"]
    else:
        source = "local-volume-fit"
        interpretation = spec["assumptions"][0]
        features = [interpretation]
    metrics = dict(source=source, interpretation=interpretation, observed_features=features, recovery=stats,
                   trace_seconds=round(traced-started, 4), wall_seconds=round(perf_counter()-started, 4))
    receipt = dict(status="complete", workflow="universal_sketch", spec=spec, files=files,
                   metrics=metrics, image=info, input=str(original), receipt=str(target),
                   concept_only=True, weights_updated=False)
    target.write_text(json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
    return receipt
