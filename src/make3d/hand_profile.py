"""Recover editable planar loops from a light-paper, dark-ink mechanical sketch."""

from dataclasses import dataclass
import math

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from scipy import ndimage


_CROSS = ndimage.generate_binary_structure(2, 1)
_MAX_SIDE = 1400
# Marching squares use the TL, TR, BR, BL bits and top/right/bottom/left edges.
_EDGES = {
    1: ((3, 0),), 2: ((0, 1),), 3: ((3, 1),), 4: ((1, 2),),
    5: ((3, 0), (1, 2)), 6: ((0, 2),), 7: ((3, 2),), 8: ((2, 3),),
    9: ((0, 2),), 10: ((0, 1), (2, 3)), 11: ((1, 2),), 12: ((1, 3),),
    13: ((0, 1),), 14: ((3, 0),),
}


@dataclass
class _InkLoop:
    x: int
    y: int
    ink: np.ndarray
    filled: np.ndarray
    area: int
    distinct_regions: int

    @property
    def width(self):
        return self.ink.shape[1]

    @property
    def height(self):
        return self.ink.shape[0]

    def contains(self, other):
        dx, dy = other.x - self.x, other.y - self.y
        if dx < 0 or dy < 0 or dx + other.width > self.width or dy + other.height > self.height:
            return False
        return bool(np.all(self.filled[dy:dy + other.height, dx:dx + other.width][other.filled]))


def _read_ink(image_path):
    with Image.open(image_path) as image:
        image = ImageOps.exif_transpose(image)
        width, height = image.size
        if min(width, height) < 32 or width * height > 25_000_000:
            return None
        image.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
        # Transparent drawings can otherwise look like solid black sheets.
        layer = image.convert("RGBA")
        paper = Image.alpha_composite(Image.new("RGBA", layer.size, "white"), layer)
    gray = np.asarray(paper.convert("L"))
    if min(gray.shape) < 24:
        return None
    light = float(np.percentile(gray, 75))
    dark = float(np.percentile(gray, 0.6))
    if light < 160 or light - dark < 27:
        return None
    threshold = light - max(24, .43 * (light - dark))
    ink = gray < threshold
    if not .003 <= np.mean(ink) <= .24:
        return None
    return ink, width, height


def _enclosed_loops(ink):
    found = []
    # A one-pixel seal repairs a short stroke gap. Source coverage is checked later.
    closed = ndimage.binary_closing(ink, _CROSS)
    labels, count = ndimage.label(closed, structure=np.ones((3, 3)))
    amounts = np.bincount(labels.ravel(), minlength=count + 1)
    minimum = max(15, round(ink.size * .000075))
    for i, (rows, cols) in enumerate(ndimage.find_objects(labels), 1):
        height, width = rows.stop - rows.start, cols.stop - cols.start
        if amounts[i] < minimum or min(height, width) < 7:
            continue
        # Work on the component only, so separate holes and stray marks remain separate.
        component = np.pad(labels[rows, cols] == i, 2)
        filled = ndimage.binary_fill_holes(component)
        regions, _ = ndimage.label(filled & ~component)
        sizes = np.bincount(regions.ravel())[1:]
        area = int(np.count_nonzero(filled))
        substantial = int(np.count_nonzero(sizes >= max(12, area * .035)))
        if substantial and sizes.max() >= area * .40:
            found.append(_InkLoop(cols.start - 2, rows.start - 2, component, filled, area, substantial))
    return sorted(found, key=lambda loop: -loop.area)


def _boundary(mask):
    tiles = (mask[:-1, :-1].astype(np.uint8) + 2*mask[:-1, 1:] +
             4*mask[1:, 1:] + 8*mask[1:, :-1])
    adj = {}
    for y, x in zip(*np.where((tiles != 0) & (tiles != 15))):
        points = ((2*x + 1, 2*y), (2*x + 2, 2*y + 1), (2*x + 1, 2*y + 2), (2*x, 2*y + 1))
        for a, b in _EDGES[int(tiles[y, x])]:
            start, end = points[a], points[b]
            adj.setdefault(start, []).append(end)
            adj.setdefault(end, []).append(start)
    if not adj or any(len(links) != 2 for links in adj.values()):
        return None
    unseen = set(adj)
    loops = []
    while unseen:
        first = min(unseen)
        route = [first]
        previous, current = first, min(adj[first])
        while current != first:
            route.append(current)
            ahead = adj[current]
            previous, current = current, ahead[0] if ahead[0] != previous else ahead[1]
        unseen.difference_update(route)
        loops.append(route)
    loops.sort(key=len, reverse=True)
    if len(loops) > 1 and len(loops[1]) > .07*len(loops[0]):
        return None
    return np.asarray(loops[0], dtype=float) / 2


def _resample(points):
    path = np.vstack([points, points[0]])
    distances = np.r_[0., np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    count = max(12, min(1550, math.ceil(distances[-1] / 1.2)))
    stamps = np.linspace(0, distances[-1], count, endpoint=False)
    samples = np.column_stack([np.interp(stamps, distances, coordinate) for coordinate in path.T])
    return ndimage.gaussian_filter1d(samples, 1.15, axis=0, mode="wrap"), distances[-1]


def _segment_distances(points, start, end):
    vector = end - start
    squared = vector @ vector
    if squared < 1.e-8:
        return np.linalg.norm(points - start, axis=1)
    progress = np.clip((points - start) @ vector / squared, 0, 1)
    return np.linalg.norm(points - (start + progress[:, None]*vector), axis=1)


def _distances_to_chord(points):
    return _segment_distances(points, points[0], points[-1])


def _knot_indices(points, tolerance):
    knots = {0, len(points)-1}
    pending = [(0, len(points)-1)]
    while pending:
        i, j = pending.pop()
        if j - i < 2:
            continue
        errors = _distances_to_chord(points[i:j + 1])
        k = i + int(np.argmax(errors))
        if errors[k - i] > tolerance:
            knots.add(k)
            if len(knots) > 72:
                return None
            pending.extend(((i, k), (k, j)))
    return sorted(knots)


def _circle(points, tolerance):
    anchor = points.mean(axis=0)
    moved = points - anchor
    x, y = moved.T
    dx, dy, _ = np.linalg.lstsq(np.c_[2*x, 2*y, np.ones(len(x))], x*x + y*y, rcond=None)[0]
    center = anchor + [dx, dy]
    d = np.linalg.norm(points - center, axis=1)
    radius = float(d.mean())
    errors = np.abs(d - radius)
    if radius < 3 or errors.max() > tolerance or np.sqrt(np.mean(errors**2)) > .62*tolerance:
        return None
    phase = np.unwrap(np.arctan2((points-center)[:, 1], (points-center)[:, 0]))
    if abs(phase[-1] - phase[0]) < 5.65:
        return None
    return [{"kind": "circle", "center": center.tolist(), "radius": radius}], errors


def _fit_arc(points, tolerance):
    if len(points) < 8:
        return None
    start, end = points[0], points[-1]
    span = np.linalg.norm(end - start)
    if span < 4:
        return None
    relative = points - (start + end)/2
    normal = np.array([start[1]-end[1], end[0]-start[0]]) / span
    heights = relative @ normal
    weight = heights @ heights
    if weight <= tolerance*tolerance or np.max(np.abs(heights)) <= tolerance:
        return None
    offset = (heights @ (np.sum(relative*relative, axis=1) - (span/2)**2)) / (2*weight)
    center = (start + end)/2 + offset*normal
    radius = np.hypot(offset, span/2)
    vectors = points - center
    phase = np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0]))
    sweep = phase[-1] - phase[0]
    if not .20 <= abs(sweep) <= 5.45:
        return None
    progress = np.diff(phase) * np.sign(sweep)
    if np.maximum(-progress, 0).sum() > .06*abs(sweep):
        return None
    errors = np.abs(np.linalg.norm(vectors, axis=1) - radius)
    if errors.max() > 1.35*tolerance or np.sqrt(np.mean(errors**2)) > .60*tolerance:
        return None
    middle = phase[0] + sweep/2
    mid_point = center + radius*np.array([np.cos(middle), np.sin(middle)])
    return {"kind": "arc", "start": start.tolist(), "mid": mid_point.tolist(), "end": end.tolist()}, errors


def _fit_piece(points, tolerance):
    length = np.linalg.norm(points[-1] - points[0])
    chord_errors = _distances_to_chord(points)
    if (length >= 2.8 and chord_errors.max() <= 1.5*tolerance
            and np.sqrt(np.mean(chord_errors**2)) <= .60*tolerance):
        return {"kind": "line", "start": points[0].tolist(), "end": points[-1].tolist()}, chord_errors
    return _fit_arc(points, tolerance)


def _resolve_rounded_corners(pieces, tolerance):
    # A thick pencil rounds otherwise straight corners. Drop an extra piece
    # only if the two intersecting lines still fit the removed ink samples.
    for q in reversed(range(len(pieces))):
        if len(pieces) <= 3:
            break
        previous, short, following = pieces[q-1], pieces[q], pieces[(q+1) % len(pieces)]
        if any(piece[0]["kind"] != "line" for piece in (previous, short, following)):
            continue
        p, a = np.asarray([previous[0]["start"], short[0]["start"]])
        b, n = np.asarray([short[0]["end"], following[0]["end"]])
        span = np.linalg.norm(b-a)
        u, v = a-p, n-b
        u_len, v_len = np.linalg.norm(u), np.linalg.norm(v)
        if span > 2.8*tolerance or min(u_len, v_len) < 3*span:
            continue
        if abs((u @ v)/(u_len*v_len)) > .40 or min((b-a) @ u, (b-a) @ v) < 0:
            continue
        step, _ = np.linalg.solve(np.column_stack((u, -v)), b-a)
        corner = a + step*u
        if max(np.linalg.norm(corner-a), np.linalg.norm(corner-b)) > 2.8*tolerance:
            continue
        distances = np.minimum(_segment_distances(short[1], p, corner), _segment_distances(short[1], corner, n))
        left = _segment_distances(previous[1], p, corner)
        right = _segment_distances(following[1], corner, n)
        if distances.max() > tolerance or max(left.max(), right.max()) > 1.5*tolerance:
            continue
        previous[0]["end"] = following[0]["start"] = corner.tolist()
        closer_left = _segment_distances(short[1], p, corner) <= _segment_distances(short[1], corner, n)
        previous[1] = np.vstack([previous[1], short[1][closer_left]])
        following[1] = np.vstack([short[1][~closer_left], following[1]])
        previous[2] = np.r_[left, distances[closer_left]]
        following[2] = np.r_[distances[~closer_left], right]
        pieces.pop(q)


def _fit_loop(points, tolerance):
    circle = _circle(points, tolerance)
    if circle is not None:
        return circle
    # Put the seam at the sharpest change in tangent so a smooth arc is rarely split in two.
    window = max(3, min(8, len(points)//20))
    incoming = points - np.roll(points, window, axis=0)
    outgoing = np.roll(points, -window, axis=0) - points
    norms = np.linalg.norm(incoming, axis=1)*np.linalg.norm(outgoing, axis=1)
    cosine = np.sum(incoming*outgoing, axis=1)/np.maximum(norms, 1.e-8)
    seam = int(np.argmin(cosine))
    points = np.roll(points, -seam, axis=0)
    points = np.vstack([points, points[0]])
    knots = _knot_indices(points, tolerance*.75)
    if knots is None or len(knots) < 3:
        return None
    scores = np.full(len(knots), np.inf)
    scores[0] = 0
    prior = [None]*len(knots)
    for stop in range(1, len(knots)):
        for start in range(stop):
            if not np.isfinite(scores[start]):
                continue
            piece = _fit_piece(points[knots[start]:knots[stop] + 1], tolerance)
            if piece is None:
                continue
            feature, errors = piece
            score = scores[start] + (1.26 if feature["kind"] == "arc" else 1)
            score += .14 * np.mean((errors/tolerance)**2)
            if score < scores[stop]:
                scores[stop], prior[stop] = score, (start, feature, errors)
    if prior[-1] is None:
        return None
    pieces = []
    index = len(knots) - 1
    while index:
        start, feature, errors = prior[index]
        pieces.append([feature, points[knots[start]:knots[index]], errors[:-1]])
        index = start
    if not 2 <= len(pieces) <= 36:
        return None
    pieces.reverse()
    _resolve_rounded_corners(pieces, tolerance)
    return [piece[0] for piece in pieces], np.concatenate([piece[2] for piece in pieces])


def _trace_loop(loop, ink, scales):
    # Bisect both stroke edges to counter the radial bias of fitting either edge alone.
    outside = ~loop.filled
    inside = loop.filled & ~loop.ink
    to_outside = ndimage.distance_transform_edt(~outside)
    to_inside = ndimage.distance_transform_edt(~inside)
    centered = (to_inside <= to_outside) & ~outside
    contour = _boundary(centered)
    if contour is None or len(contour) < 18:
        return None
    points, perimeter = _resample(contour)
    width = np.count_nonzero(loop.ink) / perimeter
    tolerance = float(np.clip(.68*width + .85, 1.6, 4.8))
    shifted = points + [loop.x, loop.y]
    nearby = np.rint(shifted).astype(int)
    dilated = ndimage.binary_dilation(ink, _CROSS)
    in_frame = ((nearby[:, 0] >= 0) & (nearby[:, 1] >= 0) &
                (nearby[:, 0] < ink.shape[1]) & (nearby[:, 1] < ink.shape[0]))
    if not in_frame.all():
        return None
    coverage = float(np.mean(dilated[nearby[:, 1], nearby[:, 0]]))
    if coverage < .94:
        return None
    fitted = _fit_loop(shifted, tolerance)
    if fitted is None:
        return None
    features, errors = fitted
    scale = float(np.mean(scales))
    for feature in features:
        for key in ("start", "end", "mid", "center"):
            if key in feature:
                feature[key] = (np.asarray(feature[key])*scales).tolist()
        if "radius" in feature:
            feature["radius"] *= scale
    return features, errors*scale, width*scale, coverage


def trace_hand_profile(image_path):
    """Return one isolated closed profile and holes in EXIF-normalized source pixels."""
    try:
        image = _read_ink(image_path)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return None
    if image is None:
        return None
    ink, width, height = image
    loops = _enclosed_loops(ink)
    if not loops:
        return None
    outer = loops[0]
    if (outer.area < .018*ink.size or outer.area > .85*ink.size or outer.distinct_regions != 1
            or outer.x < 0 or outer.y < 0 or outer.x + outer.width >= ink.shape[1]
            or outer.y + outer.height >= ink.shape[0]):
        return None
    inner = [loop for loop in loops[1:] if outer.contains(loop)]
    if (len(inner) > 16 or any(loop.distinct_regions != 1 for loop in inner)
            or any(a.contains(b) for i, a in enumerate(inner) for b in inner[i + 1:])
            or any(peer.area >= .05*outer.area and not outer.contains(peer) for peer in loops[1:])):
        return None
    if sum(np.count_nonzero(loop.ink) for loop in [outer, *inner]) < .44*np.count_nonzero(ink):
        return None
    scales = np.array([width/ink.shape[1], height/ink.shape[0]])
    fits = [_trace_loop(loop, ink, scales) for loop in [outer, *inner]]
    if any(result is None for result in fits):
        return None
    errors = np.concatenate([result[1] for result in fits])
    return {
        "width_px": width, "height_px": height, "outer": fits[0][0],
        "holes": [result[0] for result in fits[1:]],
        "fit": {"rms_error_px": float(np.sqrt(np.mean(errors**2))),
                "max_error_px": float(errors.max()),
                "stroke_width_px": float(fits[0][2]),
                "contour_ink_fraction": min(result[3] for result in fits),
                "loop_count": len(fits)},
    }
