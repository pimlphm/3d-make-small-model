"""Map the generated CAD solids to a coaxial beam, stepped sections and rotating inertia."""
import hashlib
import json
from pathlib import Path
import re

import numpy as np


def _legacy_properties(mesh):
    # Old CAD receipts predate the moment integrals. Use their watertight GLB
    # geometry for radii of gyration only. Calibrate mass with STEP BOM volume.
    center = np.array(mesh.center_mass)*1000
    moments = mesh.moment_inertia*1e6/mesh.volume
    r2 = center[0]**2 + center[1]**2
    return {"centroid_mm": center.tolist(), "polar_per_mass_mm2": moments[2, 2]+r2,
            "diametral_per_mass_mm2": (moments[0, 0]+moments[1, 1]+r2)/2}


def shaft_layouts(receipt, shafts, density):
    layouts = {p["name"]: {"supports": [], "steps": [], "disks": []} for p in shafts}
    spec = {p["name"]: p for p in receipt["spec"]["parts"]}
    machine = receipt.get("machine") or {}
    roles = {p["id"]: p["role"] for p in machine.get("components", [])}
    routes = receipt.get("load_paths") or machine.get("load_paths", [])
    bearing_map = {group:route["shaft"] for route in routes for group in route["groups"]
                   if group.endswith("_bearing_inner_race")}
    frame = {group for route in routes for group in route["groups"]} - set(layouts) - set(bearing_map)
    engine = receipt.get("workflow") in ("engine_structure", "axial_assembly")
    audit = {"solids": [], "reference_axis": "CAD +Z", "source": "CAD B-rep",
             "included_count": 0, "unresolved_count": 0, "stationary_count": 0}
    bom_path = receipt["files"].get("bom")
    if not bom_path:
        audit["source"] = "shaft-only"
        return layouts, audit
    raw = Path(bom_path).read_bytes()
    bom = json.loads(raw)
    if bom.get("units") != "mm" or not bom.get("parts"):
        raise ValueError("转子零件清单单位或实体记录不完整。")
    audit["bom_sha256"] = hashlib.sha256(raw).hexdigest()
    axis = shafts[0]["position"][:2]
    if any(not np.allclose(p["position"][:2], axis, atol=1e-7) for p in shafts) or not np.allclose(axis, 0):
        raise ValueError("轴系不共轴，无法套用同轴转子假设。")
    centers = {}
    for p in shafts:
        z = p["position"][2]
        centers[p["name"]] = (z, z+p["parameters"]["height"])
    beam_members = {}
    for shaft in shafts:
        members = shaft.get("beam_members", [])
        if not members:
            continue
        name = shaft["name"]
        pieces = [s for s in bom["parts"] if s["group"] in members]
        if sorted(s["group"] for s in pieces) != sorted(members):
            raise ValueError("未找到全部对接轴或带键槽轴。")
        params = shaft["parameters"]
        volume = np.pi * params["radius"]**2 * params["height"]
        ratio = sum(s["volume_mm3"] for s in pieces) / volume
        if not 0 < ratio <= 1 + 1e-6:
            raise ValueError("等效轴质量校核失败。")
        layouts[name]["beam_mass_ratio"] = ratio
        beam_members.update(dict.fromkeys(members, name))
    scene = None
    for solid in bom["parts"]:
        name = solid["group"]
        obj = spec[name]
        row = {"name": solid["name"], "group": name}
        audit["solids"].append(row)
        if name in layouts or name in beam_members:
            row.update(role="rotating", shaft=beam_members.get(name, name), method="distributed-beam",
                       evidence="keyed-shaft-volume" if name in beam_members else "shaft-spec")
            audit["included_count"] += 1
            continue
        role = roles.get(name)
        reason = "machine-component-role"
        if engine:
            reason = "axial-generator-rule"
            # A generated guide stage lacks a matching hub. Do not identify
            # rotating solids by looking for the word "blade" alone.
            if name in bearing_map:
                role, reason = "rotating", "bearing-inner-race-on-journal"
            elif name in frame and not name.startswith("shaft_step_"):
                role, reason = "stationary", "support-frame"
            elif name in {"inlet_spinner", "fan_rotor", "fan_disk"} or re.fullmatch(
                    r"(compressor|turbine)_rotor_\d+(_disk)?", name):
                role = "rotating"
            elif name.startswith("g") and (name.endswith("_hub") or
                    (name.endswith("_blades") and name[:-7]+"_hub" in spec)):
                role = "rotating"
            elif name == "core_rotor_drum":
                # One concept drum spans the disk seats and possibly multiple
                # spools. Counting it in addition would double-count material.
                role, reason = "unresolved", "unpartitioned-drum-overlaps-disk-seats"
                hubs = [p for k,p in spec.items() if re.fullmatch(r"(compressor|turbine)_rotor_\d+_disk",k)]
                drum = obj.get("parameters", {})
                if (len(shafts)==1 and obj.get("operation")=="tube" and hubs and
                        {"inner_radius", "outer_radius", "height"} <= drum.keys() and
                        abs(drum["inner_radius"]-shafts[0]["parameters"].get("radius",-1))<1e-6 and
                        all(abs(h.get("parameters",{}).get("bore_radius",-1)-drum["outer_radius"])<1e-6 for h in hubs)):
                    role, reason = "rotating","coaxial-drum-seat"
            elif re.search("casing|cowl|stator|combustor|inlet_lip|flange|strut|duct|pipe|outlet_|guide|nozzle", name):
                role = "stationary"
        if role != "rotating":
            key = "stationary" if role == "stationary" else "unresolved"
            row.update(role=key, method="excluded", evidence=reason if role else "role-unconfirmed")
            audit[key+"_count"] += 1
            continue
        props = solid.get("axial_inertia")
        if props is None:
            if scene is None:
                import trimesh
                scene = trimesh.load(receipt["files"]["glb"], force="scene", process=False)
                audit["source"] = "CAD volume + GLB inertia"
            transform, geometry = scene.graph[solid["name"]]
            props = _legacy_properties(scene.geometry[geometry].copy().apply_transform(transform))
        z = float(props["centroid_mm"][2])
        shaft_name = "main_shaft" if "main_shaft" in layouts else next(iter(layouts))
        if engine and name.startswith(("compressor_", "turbine_")):
            disk = spec.get(name if name.endswith("_disk") else name+"_disk", {})
            bore = disk.get("parameters",{}).get("bore_radius")
            options = [k for k,(a,b) in centers.items() if k != "main_shaft" and a <= z <= b]
            if options:
                def fit(k):
                    radius = spec[k]["parameters"].get("outer_radius",0)
                    return abs(bore-radius) if bore is not None else -radius
                shaft_name = min(options, key=fit)
        if name in bearing_map:
            shaft_name = bearing_map[name]
        if machine.get("family") == "civil_turbofan":
            shaft_name = solid.get("spool")
            if shaft_name not in layouts:
                raise ValueError("旋转实体缺少可追溯的轴系归属。")
            reason = "explicit-civil-spool"
        layout = layouts[shaft_name]
        row.update(role="rotating", shaft=shaft_name, evidence=reason, station_m=z*.001)
        audit["included_count"] += 1
        if name.endswith("_bearing_inner_race"):
            layout["supports"].append(z*.001)
        if (name.startswith("shaft_step_") or reason=="coaxial-drum-seat") and obj["operation"] == "tube":
            p = obj["parameters"]
            a = obj["position"][2]
            base = spec[shaft_name]["parameters"].get("radius")
            if base is None or abs(p["inner_radius"]-base) > 1e-5 or not np.allclose(obj["rotation"], 0):
                raise ValueError("阶梯轴局部直径无法与主轴连接。")
            layout["steps"].append((a*.001, (a+p["height"])*.001, p["outer_radius"]*.001))
            row["method"] = "distributed-shoulder"
            continue
        mass = float(solid["volume_mm3"])*density*1e-9
        jp = mass*float(props["polar_per_mass_mm2"])*1e-6
        jd = mass*float(props["diametral_per_mass_mm2"])*1e-6
        if not np.isfinite([mass, jp, jd, z]).all() or min(mass, jp, jd) <= 0:
            raise ValueError("转动零件的质量或惯量无效。")
        row.update(method="rigid-disk", mass_kg=mass, jp_kg_m2=jp, jd_kg_m2=jd)
        layout["disks"].append(row)
    return layouts, audit


def mesh_stations(start, end, layout, intervals):
    """Keep supports, shoulders and hub stations on the mesh at both resolutions."""
    span = end-start
    supports = sorted(layout["supports"])
    if not supports:
        supports = [start, end]
    if len(supports) != 2 or min(supports) < start-1e-9 or max(supports) > end+1e-9 or supports[1]-supports[0] < .01*span:
        raise ValueError("轴承内圈站位无效，未生成自动支承。")
    anchors = [start, end, *supports]
    for a,b,_ in layout["steps"]:
        if a < start-1e-9 or b > end+1e-9 or b <= a:
            raise ValueError("轴肩超出主轴范围。")
        anchors.extend([a,b])
    for row in layout["disks"]:
        if row["group"].endswith(("_disk", "_disc", "_hub")) or row["group"].startswith("rotor_disk_"):
            z = row["station_m"]
            if start < z < end and min(abs(a-z) for a in anchors) > span*.003:
                anchors.append(z)
    zs = [start]
    for z in sorted(anchors):
        if z-zs[-1] > span*1e-8:
            zs.append(z)
    # Subdivide the longest span first. Fine and coarse models retain the
    # same feature nodes even when there are many axial stages.
    target = max(16, len(zs)-1)
    while len(zs)-1 < target:
        i = int(np.argmax(np.diff(zs)))
        zs.insert(i+1, (zs[i]+zs[i+1])/2)
    if intervals == 32:
        zs = sorted(zs + [(a+b)/2 for a,b in zip(zs, zs[1:])])
    zs = np.asarray(zs)
    return zs, np.array([np.argmin(abs(zs-z)) for z in supports])


def disk_matrices(zs, disks):
    """Lump each rigid body using v_c = v_i + offset * slope_rate_i."""
    jpolar, jdiam, transl, first = np.zeros((4,len(zs)))
    for disk in disks:
        offset = disk["station_m"]-zs
        i = int(np.argmin(abs(offset)))
        m = disk["mass_kg"]
        transl[i] += m
        first[i] += m*offset[i]
        jdiam[i] += disk["jd_kg_m2"] + m*offset[i]**2
        jpolar[i] += disk["jp_kg_m2"]
        disk["local_node"] = i
        disk["axial_offset_m"] = float(offset[i])
    matrix = np.diag(np.stack([transl, jdiam, transl, jdiam], axis=1).ravel())
    ids = np.arange(0, len(matrix), 2)
    matrix[ids, ids+1] = matrix[ids+1, ids] = np.repeat(first, 2)
    return matrix, jpolar, jdiam, transl
