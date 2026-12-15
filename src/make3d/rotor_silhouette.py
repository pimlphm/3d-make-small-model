"""Optional foreground measurements. Never use pixel lengths as absolute dimensions."""
import math


def projected_diameters(image_path):
    """Sample 45 cross-axis widths on a clean, dominant, longitudinal silhouette."""
    if image_path is None:
        return None
    import numpy as np
    from PIL import Image, ImageOps
    from scipy import ndimage as ndi

    with Image.open(image_path) as raw:
        rgba = ImageOps.exif_transpose(raw).convert("RGBA")
        rgba.thumbnail((720, 720))
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    gray = np.asarray(image.convert("L"), dtype=float)
    h, w = gray.shape
    if min(w, h) < 90:
        return None
    background = np.median(np.r_[gray[0], gray[:, 0], gray[:, -1]])
    mask = np.abs(gray - background) > 33
    # Suppress a full-width footer (caption on a contrasting background).
    footer = np.flatnonzero((mask.mean(axis=1) > .975) & (np.arange(h) > .76*h))
    if len(footer):
        mask[footer[0]:, :] = False
    brush = max(1, round(min(w, h)/190))
    filled = ndi.binary_closing(mask, iterations=brush)
    labels, n = ndi.label(ndi.binary_opening(filled, iterations=2*brush))
    if not n:
        return None
    y, x = np.nonzero(labels == np.argmax(np.bincount(labels.ravel())[1:])+1)
    if len(x) < .10*h*w or len(x) < .5*mask.sum():
        return None
    points = np.array([x-x.mean(), y-y.mean()])
    moments, axes = np.linalg.eigh(np.cov(points))
    if moments[-1] < 1.6*moments[0]:
        return None
    direction = axes[:, -1]
    if direction[0] < 0:
        direction = -direction
    a = direction @ points
    b = np.array([-direction[1], direction[0]]) @ points
    width = float(np.ptp(a))
    spans = [np.ptp(b[np.abs(a-offset) <= width/88+.5]) for offset in np.linspace(a.min(), a.max(), 45)]
    if min(spans[4:-4]) < .12*max(spans):
        return None
    return {"projected_axis_deg": round(math.degrees(math.atan2(*direction[::-1])), 2),
            "projected_length_px": round(width, 2),
            "projected_diameters_px": [round(float(value), 2) for value in spans],
            "sampling": "PCA axis, 45 uniform stations on foreground at up to 720 px",
            "scale_verified": False}


def stack_proportions(image_path):
    trace = projected_diameters(image_path)
    if not trace:
        return None
    spans = trace["projected_diameters_px"]
    reversed_view = max(spans[30:]) > max(spans[:15])
    if reversed_view:
        spans = spans[::-1]
    front = max(range(1, 15), key=spans.__getitem__)
    aft = max(range(30, 44), key=spans.__getitem__)
    neck = min(range(front+6, aft-2), key=spans.__getitem__)
    if not (.46 < spans[neck]/spans[front] < .88 and spans[aft] > 1.14*spans[neck]
            and .46 < (neck-front)/(aft-front) < .88):
        return None
    # Projected end discs shorten the unoccluded interstage gap. The correction
    # for that occlusion is bounded and explicitly a modelling assumption.
    def clip(value, low, high):
        return round(max(low, min(high, value)), 4)

    return {**trace, "reverse_axis": reversed_view,
            "front_neck_rear_bins": [front, neck, aft],
            "length_diameter_ratio": clip(trace["projected_length_px"]/spans[front]-.25, 1.37, 2.35),
            "compressor_end_fraction": clip((neck-front)/(aft-front)-.09, .56, .76),
            "last_compressor_radius_fraction": clip(spans[neck-1]/spans[front], .61, .79),
            "aft_wheel_radius_fraction": clip(spans[aft]/spans[front]+.055, .85, .995)}


def short_cowl_proportions(image_path, intake_side):
    """Fit exposed-core side/cutaway references only when both shoulders are visible."""
    trace = projected_diameters(image_path)
    if not trace or abs(trace["projected_axis_deg"]) > 18:
        return None
    spans = trace["projected_diameters_px"]
    if intake_side == "right":
        spans = spans[::-1]
    fan = sorted(spans[4:16])[4]  # avoid isolated accessory bulges
    shoulder = max(range(14, 22), key=lambda i: spans[i]-spans[i+1])
    neck = min(range(21, 29), key=spans.__getitem__)
    tail = sorted(spans[35:42])[3]
    if not (.35 < fan/trace["projected_length_px"] < .70 and
            .2 < spans[neck]/fan < .45 and .4 < tail/fan < .64 and
            spans[shoulder]-spans[shoulder+1] > .105*fan and tail > 1.25*spans[neck]):
        return None

    def clip(value, low, high):
        return round(max(low, min(high, value)), 4)

    return {**trace, "reverse_axis": intake_side == "right",
            "cowl_end_fraction": clip(shoulder/44, .37, .46),
            "diameter_length_ratio": clip(fan/trace["projected_length_px"], .42, .58),
            "neck_radius_fraction": clip(spans[neck]/fan, .3, .375),
            "hot_case_radius_fraction": clip(tail/fan, .43, .565)}
