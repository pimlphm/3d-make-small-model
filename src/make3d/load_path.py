"""Trace nominal radial reactions through proven CAD interfaces.

A route is one load *path*, not the stiffness distribution between parallel
webs. Reactions are computed on the shaft side. Housing flexibility is not
included in the rotor modal or fault solve.
"""
from collections import defaultdict, deque
import math

import numpy as np


def _contact(a, b):
    from .solid_connections import _partition
    gap = a.shape.distance(b.shape)
    link = {"a": a.name, "b": b.name, "gap_mm": float(gap) if math.isfinite(gap) else None,
            "method": "gap", "connected": False}
    if not math.isfinite(gap) or gap > 1e-5:
        return link
    if any("roller" in obj.group for obj in (a,b)):
        roller, race = (a,b) if "roller" in a.group else (b,a)
        box = roller.shape.BoundingBox()
        seat = race.shape.BoundingBox()
        radius = (box.xlen+box.ylen)*.25
        radial = math.hypot(roller.shape.Center().x, roller.shape.Center().y)
        faces = [f._geomAdaptor().Cylinder().Radius() for f in race.shape.Faces()
                 if f.geomType()=="CYLINDER"]
        span = min(seat.zmax,box.zmax) - max(seat.zmin,box.zmin)
        if "inner_race" in race.group:
            error = abs(radial-radius-max(faces)) if faces else math.inf
        else:
            error = abs(radial+radius-min(faces)) if faces else math.inf
        if error<=1e-5 and span>1e-5:
            link.update(method="rolling_line", length_mm=span, connected=True)
        else:
            link["method"]="invalid_roller"
        return link
    try:
        areas = _partition([a,b])
    except ValueError as exc:
        link.update(method="interference_or_invalid", reason=str(exc))
        return link
    area = areas.get(tuple(sorted((a.name,b.name))), 0)
    method = "shared_face"
    if area<=1e-8 and gap<=1e-7:
        # Some coincident conical faces are not split by BOPAlgo_Builder.
        # Require positive common skin and zero common *solid* volume.
        try:
            common = a.shape.intersect(b.shape)
            if not common.Solids():
                area = sum(left.intersect(right).Area()
                           for left in a.shape.Shells() for right in b.shape.Shells())
                method = "common_skin"
        except Exception:
            area = 0.
    link.update(method=method if area>1e-8 else "no_seat", area_mm2=area, connected=area>1e-8)
    return link


def audit_routes(parts, routes):
    """Check one continuous physical chain, without inferring contact from names."""
    by_group = defaultdict(list)
    for p in parts:
        by_group[p.group].append(p)
    results = []
    for route in routes:
        chain = route["groups"]
        if len(chain)<2 or any(g not in by_group for g in chain):
            results.append(dict(route, connected=False, links=[], missing=[g for g in chain if g not in by_group]))
            continue
        links = []
        left = by_group[chain[0]][0]
        for right in chain[1:]:
            # Keep the same physical member on both sides of a joint.
            for candidate in by_group[right]:
                evidence = _contact(left,candidate)
                if evidence["connected"]:
                    break
            links.append(evidence)
            left = candidate
        results.append(dict(route, links=links, connected=all(edge["connected"] for edge in links)))
    return results


def catalog_routes(parts, report, connections):
    """Traverse verified OCC faces and rolling lines, never crossing a rotor twice."""
    members = {part.name:part for part in parts}
    roles = {p["id"]:p["role"] for p in report["components"]}
    graph = defaultdict(dict)
    for edge in connections["interfaces"]:
        a,b = edge["a"],edge["b"]
        graph[a][b]=graph[b][a]=edge
    paths = []
    for side in ("front","rear"):
        inner = side+"_bearing_inner_race"
        outer = side+"_bearing_outer_race"
        if inner not in members or outer not in members:
            continue
        journal = [k for k in graph[inner] if roles[members[k].group]=="rotating" and "shaft" in k]
        if not journal:
            continue
        journal.sort(key=lambda s:s!="main_shaft")
        endpoints = [side+"_mount", "support_bed","bearing_base",side+"_mounting_foot","carrier_flange",
                     "inlet_flange" if side=="front" else "outlet_flange", "bearing_cartridge",
                     "outer_casing","motor_casing",side+"_chest",side+"_pedestal"]
        # Keep only the endpoint types physically present in this design.
        target = next((k for k in endpoints if k in members), None)
        if target is None:
            continue
        start = journal[0]
        queue = deque([[start,inner]])
        seen = {start,inner}
        while queue:
            path = queue.popleft()
            node = path[-1]
            if node==target:
                if outer not in path:
                    break
                items = [members[x].group for x in path]
                station = members[inner].shape.Center().z
                links = [{**graph[a][b],"a":a,"b":b,"connected":True}
                         for a,b in zip(path,path[1:])]
                paths.append(dict(shaft="main_shaft",station_mm=station,groups=items,links=links,
                                  label=("前" if side=="front" else "后")+"支承",connected=True))
                break
            for name in sorted(graph[node]):
                if name not in seen and roles[members[name].group]!="rotating":
                    seen.add(name)
                    queue.append([*path,name])
    return paths


def support_loads(built, routes):
    """Recover reactions from the unreduced K u - M g and check force and moment."""
    from scipy.sparse.linalg import spsolve
    out=[]
    for item in built:
        shaft = item["source"]["cad_part"]
        z = item["nodes"][:,2]
        M,K = item["M"],item["K"]
        gravity = np.zeros(M.shape[0])
        gravity[2::4] = -9.80665
        force = M @ gravity
        free = np.setdiff1d(np.arange(len(gravity)),item["fixed_dofs"])
        u = np.zeros_like(force)
        u[free] = spsolve(K[free][:,free],force[free])
        support = item["support_nodes"]
        reaction = (K @ u - force)[4*support+2]
        weight = -float(force[2::4].sum())
        origin = z[0]
        # Include equivalent nodal moments from the offset rigid disks.
        moment = float((z-origin)@force[2::4] + force[3::4].sum() + (z[support]-origin)@reaction)
        residual = abs(float(sum(reaction))-weight)
        valid = (residual<=1e-6*weight and abs(moment)<=1e-6*weight*(z[-1]-origin))
        if not np.all(np.isfinite(reaction)):
            raise ValueError("轴承静反力非有限值。")
        for node,r in zip(support,reaction):
            station = float(z[node]*1000)
            matches = [p for p in routes if p["shaft"]==shaft and abs(p["station_mm"]-station)<1e-4]
            route = matches[0] if len(matches)==1 else dict(shaft=shaft,station_mm=station,
                label="待核支点",groups=[],links=[],connected=False)
            out.append(dict(route, node=int(node),reaction_y_n=float(r), rotor_weight_n=weight,
                            force_error_n=residual, moment_error_nm=abs(moment), balanced=bool(valid)))
    return out
