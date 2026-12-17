"""Supplemental isometric view of a selected CAD instance."""
from math import sqrt
from pathlib import Path

import numpy as np

from .drawing_sheet import _factor, num
from .drawing_views import _project


# Right, up and towards the observer. Keep the model's Y axis vertical.
_ISOMETRIC_BASIS = np.column_stack((
    np.array([1, 0, -1]) / sqrt(2),
    np.array([-1, 2, -1]) / sqrt(6),
    np.array([1, 1, 1]) / sqrt(3),
))
_TRUE_AXIS_LENGTH = sqrt(3 / 2)
_VIEW_BOX = (263, 92, 397, 153)


def draw_iso(s, projector, node):
    """Draw the visible mesh edges as vectors when the selected solid is available."""
    if projector is None or node not in projector.parts:
        return False
    glb = projector.files.get("glb")
    if not glb or not Path(glb).is_file():
        return False
    try:
        vertices, faces, normals, edges, pairs, sharp = projector._piece(node)
        rotated = (vertices - vertices[0]) @ _ISOMETRIC_BASIS
        bounds = np.stack((rotated.min(axis=0), rotated.max(axis=0)))
        if min(np.ptp(bounds, axis=0)[:2]) <= 1e-9:
            return False
        piece = rotated, faces, normals @ _ISOMETRIC_BASIS, edges, pairs, sharp
        view = _project([piece], bounds, "right")
    except (OSError, KeyError, ValueError):
        return False
    if not (view["visible"] or view["circles"]):
        return False

    left, bottom, right, top = _VIEW_BOX
    a, b, c, d = view["bounds"]
    factor = _factor(_TRUE_AXIS_LENGTH * max((c - a) / (right - left), (d - b) / (top - bottom)))
    scale = _TRUE_AXIS_LENGTH / factor
    x_center, y_center = (left + right) / 2, (bottom + top) / 2
    u_center, v_center = (a + c) / 2, (b + d) / 2

    def paper_xy(u, v):
        return x_center + (u - u_center) * scale, y_center + (v - v_center) * scale

    for path in view["visible"]:
        s.path([paper_xy(u, v) for u, v in path], "OUTLINE")
    for u, v, radius in view["circles"]:
        s.circle(*paper_xy(u, v), radius * scale, "OUTLINE")
    ratio = f"{num(1 / factor)}∶1" if factor < 1 else f"1∶{num(factor)}"
    s.text(x_center, 85, f"轴测图（{ratio}）", 3.5, "TABLE", center=True)
    return True
