"""Measured contours for clean, approximately horizontal axial section drawings.

This is deliberately a small image measurement tool, not a general 3D reconstructor.
It uses bilateral ink support to reject most labels and leaders. Ambiguous drawings
are rejected rather than receiving the engine example's geometry as a fallback.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import (binary_opening, gaussian_filter1d, maximum_filter1d,
                           median_filter, distance_transform_edt)
from scipy.signal import find_peaks


def _odd(value, minimum=3):
    return max(minimum, int(value) // 2 * 2 + 1)


def _smooth_outliers(values, window, tolerance):
    """Remove thin crossing leaders while retaining broad corners and tapers."""
    values = np.asarray(values, dtype=float)
    baseline = median_filter(values, size=_odd(window), mode="nearest")
    bad = np.abs(values - baseline) > tolerance
    result = values.copy()
    good = np.flatnonzero(~bad)
    if len(good) > 1:
        result[bad] = np.interp(np.flatnonzero(bad), good, values[good])
    return result, float(bad.mean())


def _longest_run(mask):
    changes = np.diff(np.r_[False, mask, False].astype(int))
    starts, stops = np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)
    if not len(starts):
        raise ValueError("No continuous bilateral casing contour was found")
    chosen = int(np.argmax(stops - starts))
    return int(starts[chosen]), int(stops[chosen] - 1)


def _continuous_core(symmetric, radial, start, end, limit, radius):
    """Trace a continuous ink-supported wall through interfering blade tips.

    A crossing blade edge can be farther from the shaft than the wall for a few
    pixels. A bounded-slope dynamic path uses wall continuity instead of taking
    that spurious outermost pixel as a casing bulge.
    """
    distance = distance_transform_edt(~symmetric[:, start:end + 1], sampling=(1, 4))
    costs = np.minimum(distance, 12) * 2 - radial[:, None] * .045
    valid = (radial[:, None] < limit[None, start:end + 1]) & (radial[:, None] > radius * .10)
    costs[~valid] = 1e8
    previous = costs[:, 0].copy()
    trace = np.zeros(costs.shape, dtype=np.int16)
    max_step = max(2, int(round(radius / (end - start) * 5)))
    choices = np.arange(-max_step, max_step + 1)
    for column in range(1, costs.shape[1]):
        shifted = np.full((len(choices), len(radial)), 1e10)
        for j, shift in enumerate(choices):
            if shift < 0:
                shifted[j, :shift] = previous[-shift:]
            elif shift > 0:
                shifted[j, shift:] = previous[:-shift]
            else:
                shifted[j] = previous
            shifted[j] += .45 * abs(shift)
        best = shifted.argmin(axis=0)
        trace[:, column] = choices[best]
        previous = shifted[best, np.arange(len(radial))] + costs[:, column]
    index = int(previous.argmin())
    result = np.empty(costs.shape[1])
    for column in range(costs.shape[1] - 1, -1, -1):
        result[column] = radial[index]
        index -= int(trace[index, column])
    return result


def _knots(x, series, count=16, minimum=8):
    """Greedily retain joint outer/core corners by normalized interpolation error."""
    selected = {0, len(x) - 1}
    for values in series:
        good = np.flatnonzero(np.isfinite(values))
        if len(good):
            selected.update((int(good[0]), int(good[-1]), int(good[np.argmax(values[good])])))
    while len(selected) < count:
        ordered = np.array(sorted(selected))
        errors = np.zeros(len(x))
        for values in series:
            good = np.isfinite(values)
            controls = ordered[np.isfinite(values[ordered])]
            if len(controls) > 1:
                fitted = np.interp(x, x[controls], values[controls])
                errors[good] = np.maximum(errors[good], np.abs(fitted[good] - values[good]))
        errors[ordered] = -1
        at = int(np.argmax(errors))
        if errors[at] < .007 and len(selected) >= minimum:
            break
        selected.add(at)
    return sorted(selected)


def _row_bands(ink, center, radius, outer, core, x0, x1, recipe, *, detect_rows=False):
    """Find opposing near-vertical blade edges, then pair them into axial rows.

    An isolated missing edge can be positioned by the measured row pitch; the
    receipt distinguishes that interpolation from directly paired edges.
    """
    height, width = ink.shape
    yy = np.arange(height)[:, None]
    radial = np.abs(yy - center)
    mask = (radial > .10 * radius) & (radial < np.maximum(core[None, :] - 4, 0))
    vertical = binary_opening(ink, structure=np.ones((_odd(radius * .025, 5), 1)))
    sigma = max(1, width / 420)
    top = gaussian_filter1d(((vertical & mask) & (yy < center)).sum(0).astype(float), sigma)
    bottom = gaussian_filter1d(((vertical & mask) & (yy > center)).sum(0).astype(float), sigma)
    allowance = _odd(width / 140)
    score = np.minimum(maximum_filter1d(top, allowance), maximum_filter1d(bottom, allowance))
    peaks, props = find_peaks(score, height=max(2, .01 * radius),
                             prominence=max(1, .005 * radius), distance=max(5, width // 160))
    peaks = peaks[(peaks >= x0) & (peaks <= x1)]
    length = x1 - x0
    groups = []
    for peak in peaks:
        if not groups or peak - groups[-1][-1] > .085 * length:
            groups.append([int(peak)])
        else:
            groups[-1].append(int(peak))
    expected = ([] if recipe["model_kind"] != "turbofan" else [("fan", 1)])
    expected += [(kind, recipe[kind + "_stages"]) for kind in ("compressor", "turbine")
                 if recipe[kind + "_stages"]]
    # Tiny isolated vertical leaders are not a blade group. No recipe-position
    # windows or fixture coordinates are used to move the detected groups.
    groups = [g for g in groups if len(g) >= 2]
    bands, evidence, warnings = {}, {}, []
    if len(groups) != len(expected):
        return bands, evidence, ["Blade groups are ambiguous; axial row positions remain procedural."]
    for (kind, count), group in zip(expected, groups):
        pairs, isolated, cursor = [], [], 0
        max_chord = (.055 if kind == "fan" else .030) * length
        while cursor < len(group):
            if cursor + 1 < len(group) and .005 * length <= group[cursor + 1] - group[cursor] <= max_chord:
                pairs.append((group[cursor] + group[cursor + 1]) / 2)
                cursor += 2
            else:
                isolated.append(group[cursor]); cursor += 1
        if detect_rows:
            # Without a labelled count, demand an unbroken pair for every row.
            if isolated or not pairs or (kind=="fan" and len(pairs)!=1) or len(pairs)>12:
                return {},{},["Ambiguous blade-edge pairs"]
            count=len(pairs)
        method = "paired-opposing-blade-edges"
        centers = pairs
        if len(pairs) == count - 1 and count >= 3 and len(isolated) == 1 and len(pairs) >= 2:
            pitch = float(np.median(np.diff(pairs)))
            candidate = pairs[-1] + pitch if isolated[0] > pairs[-1] else pairs[0] - pitch
            chord = float(np.median(np.diff(group)[np.diff(group) < max_chord]))
            if abs(abs(isolated[0] - candidate) - chord / 2) < .012 * length:
                centers = sorted(pairs + [candidate])
                method += "+one-row-center-from-measured-pitch"
        if len(centers) != count:
            warnings.append(f"{kind} row positions did not match the model's stage count; no image positions substituted.")
            continue
        bands[kind] = [round((p - x0) / length, 6) for p in centers]
        evidence[kind] = {"method": method, "edge_x_px": group,
                          "directly_paired_rows": len(pairs), "stage_count_preserved": count}
    return bands, evidence, warnings


def extract_axial_profile(image_path, recipe, *, axis_hint=None, detect_rows=False):
    """Measure a horizontal, bilaterally drawn casing and internal flow path.

    ``axis_hint`` may explicitly provide ``center_y``, ``start_x``, ``end_x`` in
    original image pixels. Its provenance is then reported as supplied guidance.
    Automatic extraction requires long bilateral contours and a clear axis.
    Length, diameter and stage counts come from the same vision-model recipe;
    only image-relative positions/radii are measured here.
    """
    path = Path(image_path)
    raw = path.read_bytes()
    gray = np.asarray(Image.open(path).convert("L"))
    height, width = gray.shape
    if min(height, width) < 80 or width < height * 1.25:
        raise ValueError("Contour measurement requires a clear horizontal axial section drawing")
    background = float(np.percentile(gray, 90))
    threshold = max(35, min(190, background - 65))
    ink = gray < threshold
    if ink.mean() < .002 or ink.mean() > .30:
        raise ValueError("Drawing has insufficient separated dark ink and light background")
    row_density = ink.sum(axis=1).astype(float)
    eligible = np.arange(int(height * .2), int(height * .8))
    center = int(axis_hint["center_y"]) if axis_hint else int(eligible[np.argmax(row_density[eligible])])
    if not 0 < center < height - 1:
        raise ValueError("Axis lies outside the drawing")
    max_radius = min(center, height - 1 - center)
    radial = np.arange(max(5, int(height * .022)), max_radius)
    tolerance = max(1, int(round(min(height, width) / 340)))
    expanded = maximum_filter1d(ink, size=2 * tolerance + 1, axis=0)
    symmetric = expanded[center - radial, :] & expanded[center + radial, :]
    outer_raw = np.where(symmetric, radial[:, None], 0).max(axis=0).astype(float)
    outer, rejected = _smooth_outliers(outer_raw, width * .045, max(4, height * .009))
    active = median_filter(outer > height * .05, size=_odd(width * .015))
    x0, x1 = _longest_run(active)
    if axis_hint:
        x0, x1 = int(axis_hint["start_x"]), int(axis_hint["end_x"])
    if not 0 <= x0 < x1 < width or x1 - x0 < .5 * width:
        raise ValueError("Casing span is ambiguous or too short for automatic contour measurement")
    # Tolerance expands binary ink. Undo it before dimensional normalization.
    outer = np.maximum(outer - tolerance, 0)
    rmax = float(np.max(outer[x0:x1 + 1]))
    if rmax < height * .08 or rmax > height * .45:
        raise ValueError("Casing radius is ambiguous")
    # Antialiasing at the very end of an open intake may leave a partial-height
    # stroke for one column. Discard only that abrupt boundary fragment.
    for _ in range(max(1, tolerance)):
        if outer[x0 + 1] - outer[x0] > .05 * rmax:
            x0 += 1
        if outer[x1 - 1] - outer[x1] > .05 * rmax:
            x1 -= 1
    span = x1 - x0
    coverage = float(np.mean(outer_raw[x0:x1 + 1] > height * .05))
    if coverage < .90:
        raise ValueError("Insufficient bilateral casing evidence; profile not accepted")
    core_limit = np.minimum(.65 * rmax, outer - .15 * rmax)
    core = np.where(symmetric & (radial[:, None] < core_limit[None, :])
                    & (radial[:, None] > .10 * rmax), radial[:, None], 0).max(axis=0).astype(float)
    bands, row_evidence, warnings = _row_bands(ink, center, rmax, outer, core, x0, x1, recipe,
                                               detect_rows=detect_rows)
    if detect_rows:
        if set(bands)!={"fan","compressor","turbine"}:
            raise ValueError("No complete, paired axial row sequence.")
        recipe={**recipe, "compressor_stages":len(bands["compressor"]), "turbine_stages":len(bands["turbine"])}
    # The front fan's upright edges are not a core casing. Begin the core behind
    # that measured band; absent fan evidence leaves the core explicitly absent.
    core_start = x0
    if "fan" in row_evidence:
        core_start = max(row_evidence["fan"]["edge_x_px"]) + max(3, int(span * .008))
    elif recipe["model_kind"] == "turbofan":
        core[:] = 0
        warnings.append("No distinct fan band; internal core contour was not accepted.")
    candidates = np.flatnonzero((core > .10 * rmax) & (np.arange(width) >= core_start)
                               & (np.arange(width) <= x1))
    core_values = np.full(width, np.nan)
    if len(candidates) > span * .35:
        start, end = _longest_run(median_filter((core > .10 * rmax) & (np.arange(width) >= core_start)
                                                & (np.arange(width) <= x1), size=_odd(span * .015)))
        interior = _continuous_core(symmetric, radial, start, end, core_limit, rmax)
        interior, _ = _smooth_outliers(interior, span * .035, rmax * .025)
        interior = median_filter(interior, size=_odd(span * .009), mode="nearest") - tolerance
        core_values[start:end + 1] = interior / rmax
    else:
        warnings.append("Internal core contour lacks continuous support; core dimensions remain procedural.")
    xx = np.arange(x0, x1 + 1)
    z = (xx - x0) / span
    outer_values = outer[xx] / rmax
    core_normalized = core_values[xx]
    indices = _knots(z, [outer_values, core_normalized], count=16)
    stations = []
    for i in indices:
        item = {"z": round(float(z[i]), 6), "outer_radius": round(float(outer_values[i]), 6)}
        if np.isfinite(core_normalized[i]):
            item["core_radius"] = round(float(core_normalized[i]), 6)
        stations.append(item)
    # Keep a denser independently sampled contour for downstream CAD comparison.
    sample_indices = np.unique(np.linspace(0, len(z) - 1, min(256, len(z))).astype(int))
    samples = [[round(float(z[i]), 6), round(float(outer_values[i]), 6)] for i in sample_indices]
    warnings += ["Only visible axisymmetric contours are measured; hidden geometry and blade airfoil sections are assumed.",
                 "The drawing's pixel aspect ratio is normalized independently to annotated L and D; it is not treated as a scale photograph.",
                 "Rotor drum/hub geometry is not uniquely observable and remains a disclosed procedural assumption."]
    profile = {"version": 1, "method": "bilateral-ink-contour-and-opposing-blade-edge-measurement",
               "fit_origin": "supplied-axis-guidance" if axis_hint else "automatic-image-measurement",
               "confidence": "medium" if rejected > .04 or warnings[:-3] else "high-for-this-clean-section",
               "image": {"sha256": hashlib.sha256(raw).hexdigest(), "size_px": [width, height],
                         "ink_threshold": threshold},
               "axis": {"orientation": "horizontal", "center_y_px": center, "start_x_px": x0,
                        "end_x_px": x1, "maximum_radius_px": rmax,
                        "guidance": axis_hint, "bilateral_coverage": round(coverage, 6),
                        "crossing_leader_rejection_fraction": round(rejected, 6)},
               "stations": stations, "blade_bands": bands, "blade_evidence": row_evidence,
               "measured_outer_samples": samples,
               "normalization": {"length_mm": recipe["length_mm"], "diameter_mm": recipe["diameter_mm"],
                                 "drawing_pixel_length_diameter_ratio": round(span / (2 * rmax), 6),
                                 "annotated_length_diameter_ratio": recipe["length_mm"] / recipe["diameter_mm"]},
               "warnings": warnings, "general_reconstruction": False}
    return validate_profile(profile, recipe)


def validate_profile(profile, recipe=None):
    """Validate bounded image measurements before the geometry compiler sees them."""
    if not isinstance(profile, dict) or profile.get("version") != 1:
        raise ValueError("Unsupported measured profile version")
    stations = profile.get("stations")
    if not isinstance(stations, list) or not 8 <= len(stations) <= 16:
        raise ValueError("Measured profile requires 8..16 stations")
    previous = -1
    for station in stations:
        z = station.get("z")
        if isinstance(z, bool) or not isinstance(z, (int, float)) or not previous < z <= 1 or z < 0:
            raise ValueError("Profile station positions must be finite, ordered fractions")
        previous = z
        for key in ("outer_radius", "core_radius", "hub_radius"):
            if key in station and (isinstance(station[key], bool) or not isinstance(station[key], (int, float))
                                   or not math.isfinite(station[key]) or not .001 <= station[key] <= 1.001):
                raise ValueError("Profile radii must be normalized positive finite fractions")
        if "outer_radius" not in station:
            raise ValueError("Every profile station needs an outer radius")
        if station.get("core_radius", 0) >= station["outer_radius"]:
            raise ValueError("Measured core must stay inside measured outer casing")
    if stations[0]["z"] != 0 or stations[-1]["z"] != 1:
        raise ValueError("Measured casing profile must cover the annotated overall length")
    for kind, positions in profile.get("blade_bands", {}).items():
        expected = 1 if kind == "fan" else (recipe.get(kind + "_stages") if recipe else None)
        if kind not in {"fan", "compressor", "turbine"} or not isinstance(positions, list) or not 1 <= len(positions) <= 12:
            raise ValueError("Unsupported measured blade band")
        if expected is not None and len(positions) != expected:
            raise ValueError("Measured blade bands cannot change model stage counts")
        if any(isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 < p < 1 for p in positions) or positions != sorted(set(positions)):
            raise ValueError("Measured blade bands must be ordered interior axial fractions")
    return profile


def adapt_profile_for_recipe(profile, recipe):
    """Keep an image's normalized shape through an explicit parameter edit.

    A changed stage count receives interpolated positions over the old measured
    band, clearly marked as a user edit rather than newly observed image rows.
    """
    adapted = json.loads(json.dumps(validate_profile(profile), allow_nan=False))
    adapted.setdefault("original_measured_blade_bands", json.loads(json.dumps(adapted.get("blade_bands", {}))))
    adapted.setdefault("original_measured_blade_evidence", json.loads(json.dumps(adapted.get("blade_evidence", {}))))
    edits = []
    normalization = adapted["normalization"]
    for field in ("length_mm", "diameter_mm"):
        if normalization[field] != recipe[field]:
            edits.append({"field": field, "image_interpretation": normalization[field], "user_requested": recipe[field]})
            normalization.setdefault("original_annotated_" + field, normalization[field])
            normalization[field] = recipe[field]
    normalization["annotated_length_diameter_ratio"] = recipe["length_mm"] / recipe["diameter_mm"]
    for kind in ("compressor", "turbine"):
        positions = adapted.get("blade_bands", {}).get(kind)
        count = recipe[kind + "_stages"]
        if positions and len(positions) != count:
            observed_positions = adapted["original_measured_blade_bands"].get(kind, positions)
            edits.append({"field": kind + "_stages", "image_interpretation": len(positions), "user_requested": count})
            if count:
                if count == len(observed_positions):
                    adapted["blade_bands"][kind] = list(observed_positions)
                    adapted["blade_evidence"][kind] = adapted["original_measured_blade_evidence"].get(kind, {})
                else:
                    method = "user-count-edit-interpolated-over-original-image-band"
                    if count == 1:
                        centers = [sum(observed_positions) / len(observed_positions)]
                    elif len(observed_positions) >= 2:
                        centers = np.linspace(observed_positions[0], observed_positions[-1], count).tolist()
                    else:
                        start, end = recipe[kind + "_start_fraction"], recipe[kind + "_end_fraction"]
                        if not 0 < start < end < 1:
                            raise ValueError(f"Expanding an originally single {kind} row requires ordered start/end fractions inside (0,1)")
                        centers = np.linspace(start, end, count).tolist()
                        method = "user-count-edit-original-single-row-expanded-using-semantic-start-end-interval"
                    adapted["blade_bands"][kind] = centers
                    adapted["blade_evidence"][kind] = {"method": method,
                                                      "original_observed_count": len(observed_positions), "requested_count": count}
            else:
                adapted["blade_bands"].pop(kind)
                adapted["blade_evidence"].pop(kind, None)
    adapted["user_edits"] = adapted.get("user_edits", []) + edits
    if edits:
        adapted["fit_origin"] = "image-contours-with-explicit-user-parameter-edits"
    return validate_profile(adapted, recipe)


def save_profile_overlay(image_path, profile, output_path):
    """Save a visible audit of accepted casing/core anchors on the original ink."""
    image = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(image)
    axis = profile["axis"]
    x0, x1, cy, radius = (axis[k] for k in ("start_x_px", "end_x_px", "center_y_px", "maximum_radius_px"))
    for key, color in (("outer_radius", "#0089bb"), ("core_radius", "#d34726")):
        for sign in (-1, 1):
            points = [(x0 + p["z"] * (x1 - x0), cy + sign * p[key] * radius)
                      for p in profile["stations"] if key in p]
            if len(points) > 1:
                draw.line(points, fill=color, width=3)
                for x, y in points:
                    draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
    for kind, positions in profile.get("blade_bands", {}).items():
        for z in positions:
            x = x0 + z * (x1 - x0)
            draw.line((x, cy - radius * .62, x, cy + radius * .62), fill="#679128", width=1)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return str(output_path)


def compare_projected_silhouette(profile, mesh_path, output_dir, *, label="candidate"):
    """Compare an actual exported side-projected CAD mesh to measured drawing ink.

    The metric addresses only normalized external side silhouette. It says
    nothing about hidden parts, plausible engineering, or arbitrary sketch ability.
    """
    import trimesh

    validate_profile(profile)
    loaded = trimesh.load(mesh_path, force="scene")
    mesh = loaded.to_geometry() if isinstance(loaded, trimesh.Scene) else loaded
    # GLB interchange units are metres. All engine DSL/export dimensions are mm.
    vertices = np.asarray(mesh.vertices, dtype=float) * (1000 if str(mesh_path).lower().endswith(".glb") else 1)
    length = profile["normalization"]["length_mm"]
    radius = profile["normalization"]["diameter_mm"] / 2
    width, height, pad = 1201, 601, 8

    def pixel(z, r):
        return (pad + z * (width - 1 - pad * 2), height / 2 - r * (height / 2 - pad))

    reference = Image.new("1", (width, height))
    sample = profile["measured_outer_samples"]
    polygon = [pixel(z, r) for z, r in sample] + [pixel(z, -r) for z, r in reversed(sample)]
    ImageDraw.Draw(reference).polygon(polygon, fill=1)
    projected = Image.new("1", (width, height))
    draw = ImageDraw.Draw(projected)
    coordinates = np.column_stack((vertices[:, 2] / length, vertices[:, 0] / radius))
    pixels = np.column_stack((pad + coordinates[:, 0] * (width - 1 - 2 * pad),
                              height / 2 - coordinates[:, 1] * (height / 2 - pad)))
    for triangle in mesh.faces:
        draw.polygon([tuple(p) for p in pixels[triangle]], fill=1)
    expected, actual = np.asarray(reference, dtype=bool), np.asarray(projected, dtype=bool)
    union, intersection = np.count_nonzero(expected | actual), np.count_nonzero(expected & actual)
    errors = []
    for column in range(pad, width - pad):
        er, ar = np.flatnonzero(expected[:, column]), np.flatnonzero(actual[:, column])
        if len(er) and len(ar):
            errors += [abs(er[0] - ar[0]) / (height / 2 - pad), abs(er[-1] - ar[-1]) / (height / 2 - pad)]
    report = {"label": label, "metric_scope": "normalized external side silhouette only; independently sampled bilateral image contour versus actual exported mesh projection",
              "image_sha256": profile["image"]["sha256"], "mesh_sha256": hashlib.sha256(Path(mesh_path).read_bytes()).hexdigest(),
              "silhouette_iou": round(intersection / max(1, union), 6),
              "mean_radial_error_fraction_of_R": round(float(np.mean(errors)), 6),
              "p95_radial_error_fraction_of_R": round(float(np.percentile(errors, 95)), 6),
              "normalization": profile["normalization"], "profile_fit_origin": profile["fit_origin"],
              "general_3d_accuracy_claim": False}
    canvas = Image.new("RGB", (width, height + 60), "white")
    rgba = np.full((height, width, 3), 250, dtype=np.uint8)
    rgba[expected & actual] = [89, 119, 137]
    rgba[expected & ~actual] = [34, 170, 203]
    rgba[actual & ~expected] = [228, 86, 63]
    canvas.paste(Image.fromarray(rgba), (0, 60))
    title = f"{label}: image contour (cyan), CAD excess (red), overlap (slate). IoU {report['silhouette_iou']:.4f}"
    ImageDraw.Draw(canvas).text((12, 12), title, fill="#202830")
    ImageDraw.Draw(canvas).text((12, 33), "Independent normalization by annotated L and D. This compares only the exterior side silhouette.", fill="#4c5862")
    folder = Path(output_dir); folder.mkdir(parents=True, exist_ok=True)
    figure = folder / f"{label}-silhouette.png"
    canvas.save(figure)
    report["overlay"] = str(figure)
    path = folder / f"{label}-silhouette.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report
