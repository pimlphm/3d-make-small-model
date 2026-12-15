"""Assembly connectivity from shared OpenCascade topology in millimetres."""
from collections import defaultdict
import math


def _partition(parts):
    """Partition copies, leaving exported parts and their individual STEP names unchanged."""
    import cadquery as cq
    from OCP.BOPAlgo import BOPAlgo_Builder

    engine = BOPAlgo_Builder()
    engine.SetNonDestructive(True)
    solids = {}
    for p in parts:
        solid, = p.shape.Solids()
        solids[p.name] = solid
        engine.AddArgument(solid.wrapped)
    engine.Perform()
    if engine.HasErrors():
        raise ValueError("装配界面布尔分割失败，未能验证实体连接。")
    owners, faces = {}, defaultdict(set)
    for name, solid in solids.items():
        images = list(engine.Modified(solid.wrapped)) or [solid.wrapped]
        for item in images:
            region = cq.Shape.cast(item)
            if region in owners and owners[region] != name:
                raise ValueError(f"零件有实体穿插：{owners[region]} / {name} ({region.Volume():.6g} mm³)")
            owners[region] = name
            for face in region.Faces():
                faces[face].add(name)
    result = defaultdict(float)
    for face, names in faces.items():
        if len(names) == 2:
            area = face.Area()
            if math.isfinite(area) and area > 1e-8:
                result[tuple(sorted(names))] += area
    return result


def _row_masters(parts):
    """Only the catalog's coaxial blade rows are repeated against continuous seats."""
    groups = defaultdict(list)
    chosen = []
    for p in parts:
        if p.operation == "airfoil_blade_row":
            groups[p.group].append(p)
            if len(groups[p.group]) > 1:
                continue
        chosen.append(p)
    for row in groups.values():
        # The compiler rotates a single trimmed B-rep about Z. Verify the
        # actual locations before transferring its joint to the other copies.
        master = row[0].shape
        center = master.Center()
        for i, part in enumerate(row[1:], 1):
            a = i * math.tau / len(row)
            x = center.x*math.cos(a) - center.y*math.sin(a)
            y = center.x*math.sin(a) + center.y*math.cos(a)
            if math.dist(part.shape.Center().toTuple(), (x,y,center.z)) > 1e-5:
                raise ValueError(f"叶片阵列位置不一致：{part.name}")
        if len(row)>1 and master.distance(row[1].shape) <= 1e-5:
            raise ValueError(f"同排相邻叶片发生接触：{row[0].group}")
    return chosen, list(groups.values())


def verify_connections(parts, components):
    """Require one connected body per rigid group and both races per rolling support."""
    by_name = {p.name:p for p in parts}
    metadata = {c["id"]:c for c in components}
    role = {p.name:metadata[p.group]["role"] for p in parts}
    rollers = {p.name:metadata[p.group]["rolling_between"] for p in parts
               if "rolling_between" in metadata[p.group]}
    rigid = [p for p in parts if p.name not in rollers]
    chosen, rows = _row_masters(rigid)
    areas = _partition(chosen)
    links = []
    neighbors = {p.name:set() for p in rigid}

    def attach(a, b, area, method):
        if role[a] != role[b]:
            raise ValueError(f"转静实体误接触：{a} / {b}")
        neighbors[a].add(b)
        neighbors[b].add(a)
        links.append({"a":a, "b":b, "area_mm2":round(area, 8), "method":method})

    for (a,b), area in sorted(areas.items()):
        attach(a, b, area, "shared_face")
    for row in rows:
        first = row[0].name
        for other in sorted(neighbors[first]):
            if by_name[other].operation not in {"tube","revolve"}:
                raise ValueError(f"叶排座面需要连续回转体：{first} / {other}")
            area = areas[tuple(sorted((first,other)))]
            for p in row[1:]:
                attach(p.name, other, area, "coaxial_pattern")
    groups = []
    unseen = set(neighbors)
    while unseen:
        stack = [min(unseen)]
        connected = set()
        while stack:
            a = stack.pop()
            if a in connected:
                continue
            connected.add(a)
            stack.extend(neighbors[a]-connected)
        unseen -= connected
        groups.append(connected)
    for kind in ("rotating", "stationary"):
        islands = [g for g in groups if role[next(iter(g))] == kind]
        if len(islands) != 1:
            names = ", ".join(f"{min(g)} ({len(g)})" for g in islands[:8])
            raise ValueError(f"装配存在断开的实体组 {kind}：{names}")
    for name, pair in rollers.items():
        roller = by_name[name].shape
        if [role[seat] for seat in pair] != ["rotating","stationary"]:
            raise ValueError(f"滚子两侧的套圈归属错误：{name}")
        # The nominal roller and race cylinders must be mutually tangent.
        bbox = roller.BoundingBox()
        radius = .5*bbox.xlen
        center = roller.Center()
        orbit = math.hypot(center.x,center.y)
        for i, seat in enumerate(pair):
            race = by_name[seat].shape
            box = race.BoundingBox()
            radial = [f._geomAdaptor().Cylinder().Radius() for f in race.Faces() if f.geomType()=="CYLINDER"]
            target = min(radial) if i else max(radial)
            if (not math.isclose(orbit + (radius if i else -radius), target, abs_tol=1e-5)
                    or bbox.zmin < box.zmin-1e-5 or bbox.zmax > box.zmax+1e-5
                    or roller.distance(race)>1e-5):
                raise ValueError(f"轴承滚道接触异常：{name} / {seat}")
            links.append({"a":name, "b":seat, "method":"rolling_line", "length_mm":round(bbox.zlen, 7)})
    return {"rigid_groups":len(groups), "rolling_elements":len(rollers), "interfaces":links,
            "shared_face_pairs":len(areas), "pattern_copies":sum(len(row)-1 for row in rows),
            "scope":"Solid partition and shared faces. Coaxial airfoil rows use the first blade on continuous seats. Roller contacts are nominal lines."}
