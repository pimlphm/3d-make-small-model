"""Check actual engineering coordinates and occlusion, independent of the sheet renderer."""
import json
import struct

import numpy as np
import pytest

from make3d.drawing_views import DrawingProjector, project_views


def _receipt(tmp_path, rows, parts=None):
    bom = tmp_path / "parts.json"
    bom.write_text(json.dumps({"units": "mm", "parts": rows}), encoding="utf-8")
    return {"files": {"bom": str(bom), "glb": str(tmp_path / "model.glb")},
            "spec": {"parts": parts or []}}


def _box_scene(tmp_path):
    # Two offset solids, a shallow front plate and a smaller block obscured
    # by the plate in front view only. GLB vertices are stored in metres.
    doc = {"asset": {"version": "2.0"}, "accessors": [], "bufferViews": [],
           "nodes": [], "meshes": [], "scenes": [{"nodes": [0, 1]}], "scene": 0}
    binary = bytearray()
    rows = []

    def buffer(array, component, kind):
        index = len(doc["bufferViews"])
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": array.nbytes})
        doc["accessors"].append({"bufferView": index, "componentType": component, "type": kind,
                                 "count": len(array)})
        binary.extend(array.tobytes())
        return index

    for i, (lo, hi) in enumerate([((-12, 4, 15), (-8, 22, 35)), ((3, 8, 20), (9, 17, 29))]):
        x, y, z = lo
        a, b, c = hi
        pts = np.array([(x,y,z), (a,y,z), (a,b,z), (x,b,z),
                        (x,y,c), (a,y,c), (a,b,c), (x,b,c)], dtype="<f4") * .001
        faces = np.array([(0,2,1), (0,3,2), (4,5,6), (4,6,7), (0,1,5), (0,5,4),
                          (1,2,6), (1,6,5), (2,3,7), (2,7,6), (3,0,4), (3,4,7)], dtype="<u4")
        pos = buffer(pts, 5126, "VEC3")
        idx = buffer(faces.ravel(), 5125, "SCALAR")
        name = "blocks_%03d" % i
        doc["nodes"].append({"mesh": i, "name": name})
        doc["meshes"].append({"primitives": [{"indices": idx, "attributes": {"POSITION": pos}}]})
        rows.append({"name": name, "group": "blocks", "bounds_mm": [lo, hi]})
    doc["buffers"] = [{"byteLength": len(binary)}]
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 28+len(raw)+len(binary), len(raw), b"JSON")
    (tmp_path / "model.glb").write_bytes(header + raw + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    return _receipt(tmp_path, rows)


def _points(paths):
    return {tuple(round(v, 4) for v in pt) for path in paths for pt in path}


def test_first_angle_and_visibility(tmp_path):
    views = project_views(_box_scene(tmp_path), group="blocks")
    json.dumps(views, allow_nan=False)
    assert views["bounds_mm"] == [[-12, 4, 15], [9, 22, 35]]
    assert views["front"]["bounds"] == [15, 4, 35, 22]
    assert views["top"]["bounds"] == [15, -12, 35, 9]
    assert views["end"]["bounds"] == [-9, 4, 12, 22]
    assert _points(views["front"]["visible"]) == {(15, 4), (15, 22), (35, 4), (35, 22)}
    assert _points(views["front"]["hidden"]) == {(20, 8), (20, 17), (29, 8), (29, 17)}
    assert (20, 9) in _points(views["top"]["visible"])
    assert (-9, 17) in _points(views["end"]["visible"])
    # The X=0 plane falls between both pieces. No invented section.
    assert views["section"] is None


def test_scene_cached_and_individual_section(tmp_path):
    projector = DrawingProjector(_box_scene(tmp_path))
    projector.project(node_name="blocks_000", section=False)
    (tmp_path / "model.glb").unlink()
    part = projector.project(node_name="blocks_001")
    assert part["bounds_mm"] == [[3, 8, 20], [9, 17, 29]]
    assert not part["front"]["hidden"]
    cut = part["section"]
    assert cut["plane_x_mm"] == 6
    assert _points(cut["visible"]) == {(20, 8), (20, 17), (29, 8), (29, 17)}
    assert cut["hatch"]
    with pytest.raises(ValueError):
        projector.project(node_name="missing")
    with pytest.raises(ValueError):
        projector.project(node_name="blocks_000", group="blocks")


def test_exact_offset_hollow_shaft_and_hidden_rim(tmp_path):
    spec, rows = [], []
    for name, r, z in (("collar", 12, 15), ("shaft", 7, 35)):
        spec.append({"name": name, "operation": "tube", "position": [3, 5, z],
                     "parameters": {"outer_radius": r, "inner_radius": 4, "height": 20}})
        rows.append({"name": name, "group": name,
                     "bounds_mm": [[3-r, 5-r, z], [3+r, 5+r, z+20]]})
    receipt = _receipt(tmp_path, rows, spec)
    v = project_views(receipt)
    assert v["end"]["circles"] == [[-3, 5, 4], [-3, 5, 12]]
    assert v["end"]["hidden_circles"] == [[-3, 5, 7]]
    assert v["section"]["plane_x_mm"] == 3
    assert all(abs((p[1]+q[1])/2 - 5) >= 4 for p, q in v["section"]["hatch"])
    shaft = project_views(receipt, node_name="shaft", section=False)
    assert shaft["section"] is None
    assert [[35, 1], [55, 1]] in shaft["front"]["hidden"]
    assert [[35, -4], [55, -4]] in shaft["top"]["visible"]
    assert shaft["end"]["circles"] == [[-3, 5, 4], [-3, 5, 7]]


def test_no_mismatched_part_name_or_unit(tmp_path):
    receipt = _box_scene(tmp_path)
    path = tmp_path / "parts.json"
    doc = json.loads(path.read_text())
    doc["parts"][0]["name"] = "stale"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        project_views(receipt)
    doc["units"] = "inch"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        DrawingProjector(receipt)


def test_keyed_flange_no_double_lines_on_end_faces():
    from make3d.drawing_views import _profile_views

    # The long arc goes through the bottom of the 5 mm bore. A keyway opens
    # towards +Y, an off-centre bolt hole must appear to the left in end view.
    key = [{"kind": "arc", "start": [-3, 4], "mid": [0, -5], "end": [3, 4]},
           {"kind": "line", "start": [3, 4], "end": [3, 7]},
           {"kind": "line", "start": [3, 7], "end": [-3, 7]},
           {"kind": "line", "start": [-3, 7], "end": [-3, 4]}]
    item = {"position": [0, 0, 11], "parameters": {
        "height": 3, "outer": [{"kind": "circle", "center": [0, 0], "radius": 25}],
        "holes": [key, [{"kind": "circle", "center": [13, 2], "radius": 1.75}]]}}
    views = {"front": {}, "top": {}, "end": {}}
    _profile_views(views, item)
    assert views["end"]["circles"] == [[0, 0, 25], [-13, 2, 1.75]]
    assert {-3, 3} == {x for x, y in views["end"]["visible"][0] if y == 7}
    for key in ("front", "top"):
        v = views[key]
        assert len(v["visible"]) == 1
        assert all(x1 == 11 and x2 == 14 and y1 == y2 for (x1, y1), (x2, y2) in v["hidden"])
    assert {round(y, 4) for (x, y), _ in views["front"]["hidden"]} == {-5, 4, 7, .25, 3.75}
    assert {round(y, 4) for (x, y), _ in views["top"]["hidden"]} == {-5, 5, -3, 3, 11.25, 14.75}


@pytest.mark.parametrize("reverse", [False,True])
def test_circle_recognition_needs_a_complete_turn(reverse):
    from make3d.drawing_views import _circles

    def path(angles,r=10):
        pts=[[float(11+r*np.cos(t)),float(9+r*np.sin(t))] for t in angles]
        pts.append(pts[0])
        return pts[::-1] if reverse else pts

    rim=path(np.linspace(0,2*np.pi,32,endpoint=False))
    # The chord closing a partial arc, a retraced blade-seat edge, and a
    # short arc closed by a short chord must all stay editable polylines.
    partial=path(np.linspace(0,1.5*np.pi,40))
    a=np.linspace(0,.09,24)
    blade=path(np.r_[a,a[-2:0:-1]],r=210)
    short=path(a,r=210)
    twice=path(np.linspace(0,4*np.pi,64,endpoint=False))
    v=dict(visible=[rim,partial,blade],hidden=[rim,short,twice],circles=[],hidden_circles=[])
    _circles(v,30)
    assert v["visible"]==[partial,blade]
    assert v["hidden"]==[short,twice]
    for key in ("circles","hidden_circles"):
        assert len(v[key])==1
        assert v[key][0]==pytest.approx([11,9,10])
