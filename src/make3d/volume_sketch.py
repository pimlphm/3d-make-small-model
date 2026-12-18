"""Bounded single-view lifting for sparse drawings with explicit depth cues.

An ellipse at a terminal section or an internal Y junction is evidence. A
plain rounded rectangle, flat ring or regular hexagon alone is ambiguous.
Return None on conflicting features so the profile tools retain slots/holes.
"""
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .cad import validate_cad
from .hand_profile import _boundary, _knot_indices, _resample


@dataclass
class Volume:
    spec: dict
    outline: np.ndarray
    lines: list
    evidence: dict
    note: str


def _model(name, operation, params, note):
    return validate_cad(dict(
        name="sketch_"+name, units="mm",
        assumptions=[note, "未标尺寸按模型最长边 100 mm 估算。背面、材料、内孔与公差需要实测确认。"],
        parts=[dict(name=name+"_01", operation=operation, parameters=params, position=[0, 0, 0],
                    rotation=[0, 0, 0], color=[.32, .55, .69, 1.])]))


def _cuboid(loop, mask):
    """Require both a six-sided projection and three actual converging strokes."""
    samples, _ = _resample(loop)
    # Start at the corner farthest from the centroid, not a pen seam.
    i = np.argmax(np.linalg.norm(samples-samples.mean(axis=0), axis=1))
    closed = np.roll(samples, -i, axis=0)
    closed = np.vstack([closed, closed[0]])
    span = np.ptp(loop, axis=0).max()
    for f in (.014, .025, .037):
        knots = _knot_indices(closed, f*span)
        if knots and len(knots) == 7:
            break
    else:
        return
    p = closed[knots[:-1]]
    sides = np.roll(p, -1, axis=0)-p
    lengths = np.linalg.norm(sides, axis=1)
    if lengths.min() < .12*span:
        return
    # Three opposite edge pairs must have similar directions and lengths.
    d = sides/lengths[:, None]
    if (d[:3]*d[3:]).sum(axis=1).max() > -.95 or (lengths[:3]/lengths[3:]).max() > 1.48:
        return
    if (lengths[:3]/lengths[3:]).min() < .68:
        return
    distances = ndimage.distance_transform_edt(~mask)
    for parity in (0, 1):
        tips = p[parity::2]
        adjacent = np.roll(p, -1, axis=0)[parity::2]
        centers = tips+np.roll(tips, -1, axis=0)-adjacent
        center = centers.mean(axis=0)
        if np.linalg.norm(centers-center, axis=1).max() > .10*span:
            continue
        rays = center+(tips[:, None]-center)*np.linspace(0, .89, 30)[:, None]
        query = np.rint(rays).astype(int)
        if np.any(query < 0) or np.any(query >= np.array(mask.shape[::-1])):
            continue
        err = distances[query[..., 1], query[..., 0]]
        if (err <= max(2., .019*span)).mean(axis=1).min() < .84:
            continue
        # Orthographic projection of three orthogonal unit axes gives
        # sum_i (v_i v_i^T / L_i^2) = I. Oblique cabinet drawings need a
        # projected-length estimate if this system has no stable solution.
        vec = (sides[:3]-sides[3:])*.5
        x, y = vec.T
        mat = np.array([x*x, y*y, x*y])
        coeff, *_ = np.linalg.lstsq(mat, [1., 1., 0.], rcond=None)
        sizes = np.linalg.norm(vec, axis=1)
        factors = np.sqrt(np.maximum(0, coeff))*sizes
        metric = factors.min() > .32 and factors.max() < 1.01 and np.linalg.cond(mat) < 60
        if metric:
            sizes = 1/np.sqrt(coeff)
        sizes = sizes[np.argsort(-sizes)]
        scale = 100/float(sizes[0])
        params = dict(size=np.round(sizes*scale, 4).tolist())
        note = ("依据三组对棱和内部三棱交点，按正投影估算长、宽、高。" if metric else
                "依据三组对棱和内部三棱交点构建立体方块。斜投影的深度采用可见棱长估算。")
        return Volume(_model("cuboid", "box", params, note), p, [[center, tip] for tip in tips],
                      dict(volume_mode="cuboid", mm_per_px=scale, axis_fit="orthographic" if metric
                           else "oblique", junction_px=np.round(center, 2).tolist()), note)


def _cap(region):
    """Fit the opening of a sketched cylinder using area moments."""
    xy = np.argwhere(region)[:, ::-1]
    center = xy.mean(axis=0)
    moments = np.cov(xy.T, bias=True)
    vals, axes = np.linalg.eigh(moments)
    minor, major = 2*np.sqrt(np.maximum(vals, 0.))
    if minor < 3 or major < 9 or not .10 < minor/major < .74:
        return
    rim = region & ~ndimage.binary_erosion(region)
    boundary = np.argwhere(rim)[:, ::-1]
    rho = np.linalg.norm((boundary-center) @ axes/[minor, major], axis=1)
    if np.quantile(abs(rho-1), .90) > max(.092, 1.4/minor):
        return
    return center, axes[:, 0], minor, major


def _rotated(loop, center, axis, cap=None):
    """Bin the two silhouette sides in axial coordinates and check agreement."""
    transverse = np.array([-axis[1], axis[0]])
    z, r = np.array([axis, transverse]) @ (loop-center).T
    if cap is not None and z.max() < -z.min():
        axis, z = -axis, -z
    n = int(np.ceil(np.ptp(z)))+1
    ix = np.floor(z-z.min()+.5).astype(int)
    low, high = np.full(n, np.inf), np.full(n, -np.inf)
    np.minimum.at(low, ix, r)
    np.maximum.at(high, ix, r)
    valid = np.flatnonzero(high >= low)
    if valid.size < .94*n or n < 34:
        return
    t = np.arange(n)
    lo, hi = (np.interp(t, valid, v[valid]) for v in (low, high))
    radius = (hi-lo)/2
    radius = ndimage.median_filter(radius, size=max(3, n//75 | 1))
    tilt = 1.
    start, stop = 0, n
    if cap is not None:
        short, long = cap
        start = int(round(-z.min()))
        pen = start-short
        if not -.03*long <= pen < .21*long or n-start < long*.85:
            return
        if abs(radius[start]-(long+pen)) > max(3., .10*long):
            return
        # The ellipse's minor/major ratio gives the axial foreshortening.
        ratio = start / max(radius[start], 1.)
        if not .095 <= ratio <= .81:
            return
        tilt = np.sqrt(1-ratio**2)
        # The far curved rim is part of the end face, not a taper to zero.
        stop = n-start
        for _ in range(4):
            end_radius = radius[max(start, stop-1)]
            stop = n-round(ratio*end_radius)
        if stop-start < max(20, long*.7):
            return
    else:
        if n < 1.38*2*radius.max() or np.min([radius[0], radius[-1]]) < .05*radius.max():
            return
    size = radius[start:stop]
    if size.min() < 2 or size.max() < 8:
        return
    midpoints = (lo+hi)[start:stop]*.5
    if cap is None:
        # For a tilted drawing with unlike ends the bounding-box centre
        # need not lie on the centreline. Refit the transverse offset.
        offset = float(np.median(midpoints))
        center = center+offset*transverse
        midpoints -= offset
    residual = abs(midpoints)
    if np.quantile(residual, .90) > max(2.4, size.max()*(.09 if cap else .048)):
        return
    if cap is None:
        # Without a visible end cap only accept a bilateral silhouette
        # with a marked neck/shoulder. Rectangles and plain tapers stay 2D.
        margin = max(3, len(size)//16)
        mid = size[margin:-margin]
        ends = [np.median(size[:margin]), np.median(size[-margin:])]
        # A waist has clearly wider sections on BOTH sides; measuring
        # the order matters, otherwise a simple trapezoid qualifies.
        shoulders = np.minimum(np.maximum.accumulate(mid), np.maximum.accumulate(mid[::-1])[::-1])
        excursion = max((shoulders-mid).max(), mid.max()-max(ends))
        if excursion < .22*size.max() or min(ends) < .20*size.max():
            return
        if min(size[0]/ends[0], size[-1]/ends[-1]) < .70:
            return
    stations = np.arange(len(size))/tilt
    scale = float(100/max(stations[-1], size.max()*2))
    contour = np.column_stack([size, stations])
    knots = _knot_indices(contour, max(1.5, size.max()*.025))
    if not knots or len(knots) > 25:
        return
    outer = contour[knots]
    # Do not turn a one-pixel pen wobble into a conical face.
    if np.ptp(size) <= max(2., .035*size.max()):
        outer = outer[[0, -1]].copy()
        outer[:, 0] = np.median(size)
    profile = np.vstack([[0., 0.], outer, [0., stations[-1]]])
    params = dict(profile=np.round(profile*scale, 5).tolist(), angle=360)
    note = ("依据椭圆端面与两侧轮廓，按圆截面回转并估算轴向缩短。" if cap else
            "依据两侧轮廓和变径肩部推测回转体。圆截面和不可见深度为假设。")
    axis_line = [center+axis*(i+z.min()) for i in (start, stop-1)]
    stats = dict(volume_mode="revolved", mm_per_px=scale, stations=len(outer),
                 symmetry_error_px=round(float(np.quantile(residual, .9)), 3),
                 axis_px=np.round(axis_line, 2).tolist(), ellipse_detected=cap is not None)
    return Volume(_model("revolved", "revolve", params, note), loop, [axis_line], stats, note)


def infer_volume(ink):
    """Return a single editable solid only for one dominant, unambiguous object."""
    if min(ink.shape) < 32:
        return
    joined = ndimage.minimum_filter(ndimage.maximum_filter(ink, 3), 3)
    labels, count = ndimage.label(joined, np.ones((3, 3)))
    if not count:
        return
    counts = np.bincount(labels.ravel())[1:]
    largest = counts.argmax()
    if counts[largest] < .95*counts.sum():
        return
    outline = labels == largest+1
    solid = ndimage.binary_fill_holes(outline)
    if solid.sum() < ink.size*.015 or np.any(solid & ink & ~outline):
        return
    faces, count = ndimage.label(solid & ~outline)
    areas = np.bincount(faces.ravel())[1:]
    ids = np.flatnonzero(areas > max(20, solid.sum()*.006))+1
    if len(ids) > 3 or (len(ids) and outline.sum() > solid.sum()*.45):
        return
    loop = _boundary(np.pad(solid, 1))
    if loop is None or len(loop) < 54:
        return
    loop -= 1
    if len(ids) == 3:
        block = _cuboid(loop, joined)
        if block:
            return block
    if len(ids) >= 2:
        # Transparent line drawings may include a second full end ellipse.
        caps = [c for i in ids if (c := _cap(faces == i)) is not None]
        if len(ids) == 3:
            if len(caps) != 2:
                return
            (c1, d1, a1, b1), (c2, d2, a2, b2) = caps
            separation = c2-c1
            if (abs(d1 @ d2) < .97 or abs(a1/b1-a2/b2) > .12 or
                    abs(d1 @ separation) < .97*np.linalg.norm(separation)):
                return
        for center, axis, a, b in caps:
            result = _rotated(loop, center, axis, (a, b))
            if result:
                return result
        return
    if len(ids) == 1 and areas[ids[0]-1] < solid.sum()*.60:
        return
    # Try both page axes, and PCA to recover tilted drawings.
    center = .5*(loop.max(axis=0)+loop.min(axis=0))
    axis = np.linalg.eigh(np.cov(loop.T))[1][:, -1]
    for direction in (np.array([1., 0.]), np.array([0., 1.]), axis):
        result = _rotated(loop, center, direction)
        if result:
            return result
