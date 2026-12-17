"""Assemble a stationary concept FE model from a Studio CAD job."""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy import linalg, ndimage, sparse
from scipy.sparse import linalg as sparse_linalg


MATERIAL = {"label": "概念钢材", "density_kg_m3": 7850.0, "young_modulus_pa": 206e9, "poisson_ratio": 0.3}
MODE_COUNT = 6
SHAFT_NAMES = {"main_shaft", "high_pressure_shaft", "intermediate_pressure_shaft"}
HEX_CORNERS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                        [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])


def _modes(mass, stiffness, free, rigid_count):
    m, k = mass[free][:, free], stiffness[free][:, free]
    mass_diag = m.diagonal()
    if not np.all(np.isfinite(mass_diag) & (mass_diag > 0)):
        raise ValueError("有限元质量矩阵的对角项检查未通过。")
    lower_count = rigid_count + MODE_COUNT
    if m.shape[0] <= 400:
        eigenvalues, eigenvectors = linalg.eigh(k.toarray(), m.toarray(), subset_by_index=[0, lower_count-1])
    else:
        # A small negative shift avoids factorizing the rigid-body nullspace.
        frequency_scale = float(k.diagonal().max() / mass_diag.max())
        shift = -frequency_scale*1e-5
        # The shifted symmetric graph admits minimum-degree reordering.
        # Reuse one sparse factorization for every inverse iteration.
        solve = {}
        if rigid_count == 6:
            try:
                factor = sparse_linalg.splu((k-shift*m).tocsc(), permc_spec="MMD_AT_PLUS_A",
                                            options={"SymmetricMode": True})
                solve["OPinv"] = sparse_linalg.LinearOperator(k.shape, factor.solve, dtype=k.dtype)
            except (RuntimeError, ValueError):
                pass  # Retain ARPACK's default factorization as fallback.
        eigenvalues, eigenvectors = sparse_linalg.eigsh(
            k, k=lower_count, M=m, sigma=shift, which="LM", tol=1e-9, **solve,
            v0=np.random.default_rng(0).standard_normal(m.shape[0]))
    indices = np.argsort(eigenvalues)
    eigenvalues, eigenvectors = eigenvalues[indices], eigenvectors[:, indices]
    elastic = eigenvalues[rigid_count:]
    if elastic[0] <= 0 or (rigid_count and np.max(abs(eigenvalues[:rigid_count])) > 1e-5*elastic[0]):
        raise ValueError("有限元刚体模态或刚度检查未通过。")
    modes = eigenvectors[:, rigid_count:]
    force = k @ modes
    inertia = (m @ modes) * elastic
    residual = float(np.max(np.linalg.norm(force-inertia, axis=0) /
                            (np.linalg.norm(force, axis=0) + np.linalg.norm(inertia, axis=0))))
    if not math.isfinite(residual) or residual > 1e-5:
        raise ValueError("有限元模态残差超出数值容差。")
    full_modes = np.zeros((mass.shape[0], MODE_COUNT))
    full_modes[free] = modes
    return np.sqrt(elastic)/(2*math.pi), full_modes, residual


def _assemble(connectivity, mass, stiffness, nodes, dofs_per_node):
    dofs = (connectivity[:, :, None]*dofs_per_node + np.arange(dofs_per_node)).reshape(len(connectivity), -1)
    shape = (len(nodes)*dofs_per_node,)*2
    if shape[0] < 2**31:
        dofs = dofs.astype(np.int32)

    def assemble(element):
        # Consistent Hex8 mass has no coupling between x, y and z.
        # Skip structural zeros before expanding the element stencil.
        i, j = np.nonzero(element)
        rows, columns = dofs[:, i].ravel(), dofs[:, j].ravel()
        values = np.tile(element[i, j], len(dofs))
        matrix = sparse.csr_matrix((values, (rows, columns)), shape=shape)
        matrix.eliminate_zeros()
        return matrix
    return assemble(mass), assemble(stiffness)


def _shaft(shaft, intervals, layout=None):
    from .rotor_assembly import disk_matrices, mesh_stations
    layout = layout or {"supports": [], "steps": [], "disks": []}
    p = shaft["parameters"]
    outer = p["outer_radius" if shaft["operation"] == "tube" else "radius"]/1000
    inner = p.get("inner_radius", 0)/1000
    pos = np.array(shaft["position"])/1000
    zs, supports = mesh_stations(pos[2], pos[2]+p["height"]/1000, layout, intervals)
    nodes = np.tile(pos, (len(zs), 1))
    nodes[:,2] = zs
    elements = np.column_stack([np.arange(len(zs)-1), np.arange(1,len(zs))])
    young, nu, rho = MATERIAL["young_modulus_pa"], MATERIAL["poisson_ratio"], MATERIAL["density_kg_m3"]
    # The equivalent shaft keeps the nominal bending section. Calibrate
    # beam inertia to the actual material left after keyways and end gaps.
    rho *= layout.get("beam_mass_ratio", 1.)
    disk_matrix, jp, jd, lumps = disk_matrices(zs, layout["disks"])
    mass = disk_matrix.copy()
    stiffness = np.zeros_like(mass)
    radii, beam_mass = [], 0.
    for i, ell in enumerate(np.diff(zs)):
        center = (zs[i]+zs[i+1])/2
        step = [r for a,b,r in layout["steps"] if a <= center < b]
        if len(step)>1:
            raise ValueError("阶梯轴存在重叠的轴段。")
        r = step[0] if step else outer
        radii.append(r)
        area = math.pi * (r**2-inner**2)
        inertia = math.pi/4 * (r**4-inner**4)
        beam_mass += rho * area * ell
        ratio2 = (inner/r)**2
        shear_factor = 6*(1+nu)*(1+ratio2)**2 / ((7+6*nu)*(1+ratio2)**2 + (20+12*nu)*ratio2)
        bending = np.array([0,-1/ell,0,1/ell])
        shear = np.array([-1/ell,-.5,1/ell,-.5])
        ke = (young*inertia*np.outer(bending,bending) +
              shear_factor*young/(2*(1+nu))*area*np.outer(shear,shear))*ell
        interpolation = np.array([[2.,1.],[1.,2.]])*rho*ell/6
        for base in (4*i,4*i+2):
            dofs = base+np.array([0,1,4,5])
            stiffness[np.ix_(dofs,dofs)] += ke
            u,t = dofs[::2], dofs[1::2]
            mass[np.ix_(u,u)] += area*interpolation
            mass[np.ix_(t,t)] += inertia*interpolation
    fixed_dofs = (4*supports[:,None]+np.array([0,2])).ravel()
    free = np.setdiff1d(np.arange(mass.shape[0]), fixed_dofs)
    if not np.isclose(mass[0::4,0::4].sum(), beam_mass+lumps.sum(), rtol=1e-10):
        raise ValueError("轴系质量守恒校核失败。")
    mass, stiffness = sparse.csr_matrix(mass), sparse.csr_matrix(stiffness)
    freq, modes, residual = _modes(mass, stiffness, free, 0)
    return {"nodes": nodes, "elements": elements, "M": mass, "K": stiffness, "frequencies": freq,
            "modes": modes, "fixed_dofs": fixed_dofs, "support_nodes": supports, "residual": residual,
            "disk_polar_kg_m2": jp, "disk_diametral_kg_m2": jd, "disk_mass_kg": lumps,
            "outer_radii_m": np.array(radii),
            "source": {"cad_part": shaft["name"], "outer_radius_m": outer, "inner_radius_m": inner,
                       "end_z_m": zs[[0,-1]].tolist(), "support_stations_m": zs[supports].tolist(),
                       "support_source": "CAD bearing centers" if layout["supports"] else "assumed ends",
                       "mass_kg": float(beam_mass+lumps.sum()), "beam_mass_kg": float(beam_mass),
                       "rotating_attachment_mass_kg": float(lumps.sum()), "attachment_count": len(layout["disks"]),
                       "section_count": len(set(radii)), "axial_step_count": len(layout["steps"])}}


def _hex_matrices(cell_m):
    signs = 2*HEX_CORNERS - 1
    young, poisson, rho = MATERIAL["young_modulus_pa"], MATERIAL["poisson_ratio"], MATERIAL["density_kg_m3"]
    lam = young*poisson / ((1+poisson)*(1-2*poisson))
    mu = young/(2*(1+poisson))
    elasticity = np.diag([2*mu]*3 + [mu]*3)
    elasticity[:3, :3] += lam
    weight = np.prod(cell_m)/8
    mass, stiffness = np.zeros((24, 24)), np.zeros((24, 24))
    for natural in signs / math.sqrt(3):
        shape_factors = (1 + signs*natural) / 2
        values = np.prod(shape_factors, axis=1)
        gradient = np.column_stack([signs[:, axis]*np.prod(np.delete(shape_factors, axis, axis=1), axis=1)/cell_m[axis]
                                    for axis in range(3)])
        bx, by, bz = gradient.T
        strain = np.zeros((6, 24))
        strain[0, 0::3], strain[1, 1::3], strain[2, 2::3] = bx, by, bz
        strain[3, 0::3], strain[3, 1::3] = by, bx
        strain[4, 1::3], strain[4, 2::3] = bz, by
        strain[5, 0::3], strain[5, 2::3] = bz, bx
        mass += rho * np.kron(np.outer(values, values), np.eye(3))*weight
        stiffness += strain.T @ elasticity @ strain * weight
    return mass, stiffness


def _z_prism(shape, origin, extents):
    """Certify a constant XY section from exact STEP faces, including bores.

    Every wall must be parallel to Z and every cap at a bounding end.
    A blind hole, step, draft, fillet or unrecognised surface falls back
    to independent classification of all voxel centres.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane

    bottom, top = origin[2], origin[2]+extents[2]
    ends = set()
    try:
        for face in shape.Faces():
            surface = BRepAdaptor_Surface(face.wrapped)
            kind = surface.GetType()
            if kind == GeomAbs_Cylinder:
                direction = surface.Cylinder().Axis().Direction()
                if math.hypot(direction.X(), direction.Y()) > 1e-12:
                    return False
            elif kind == GeomAbs_Plane:
                plane = surface.Plane()
                normal = plane.Axis().Direction()
                if abs(normal.Z()) <= 1e-12:
                    continue
                if math.hypot(normal.X(), normal.Y()) > 1e-12:
                    return False
                z = plane.Location().Z()
                if abs(z-bottom) <= 1e-8:
                    ends.add(0)
                elif abs(z-top) <= 1e-8:
                    ends.add(1)
                else:
                    return False
            else:
                return False
    except (AttributeError, ValueError, RuntimeError):
        return False
    return len(ends) == 2


def _solid_mesh(shape, divisions):
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_IN
    from OCP.gp import gp_Pnt

    box = shape.BoundingBox()
    origin = np.array([box.xmin, box.ymin, box.zmin])
    extents = np.array([box.xlen, box.ylen, box.zlen])
    if np.any(extents <= 0):
        raise ValueError("STEP 实体包围盒无效。")
    counts = np.maximum(2, np.ceil(divisions*extents/extents.max()).astype(int))
    cell_mm = extents / counts
    indices = np.indices(tuple(counts)).reshape(3, -1).T
    classifier = BRepClass3d_SolidClassifier(shape.wrapped)
    layers = int(counts[2]) if _z_prism(shape, origin, extents) else 1
    sample = indices[::layers]
    occupied = np.empty(len(sample), dtype=bool)
    for index, point in enumerate(origin + (sample+.5)*cell_mm):
        classifier.Perform(gp_Pnt(*point), 1e-8)
        occupied[index] = classifier.State() == TopAbs_IN
    if layers > 1:
        occupied = np.repeat(occupied, layers)
    _, count = ndimage.label(occupied.reshape(tuple(counts)))
    if count != 1:
        return None
    corners = indices[occupied, None, :] + HEX_CORNERS
    grid_shape = tuple(counts+1)
    # C-order linear grid IDs preserve the previous lexicographic ordering.
    flat = np.ravel_multi_index(corners.reshape(-1, 3).T, grid_shape)
    used, connectivity = np.unique(flat, return_inverse=True)
    grid_points = np.column_stack(np.unravel_index(used, grid_shape))
    nodes_m = (origin + grid_points*cell_mm)/1000
    volume_mm3 = float(shape.Volume())
    voxel_volume_mm3 = float(occupied.sum()*np.prod(cell_mm))
    if not (volume_mm3 > 0 and .65 <= voxel_volume_mm3 / volume_mm3 <= 1.35):
        return None
    return nodes_m, connectivity.reshape(-1, 8), cell_mm/1000, volume_mm3


def _solid(shape, index, divisions):
    mesh = _solid_mesh(shape, divisions)
    if mesh is None:
        mesh = _solid_mesh(shape, divisions+6)
    if mesh is None:
        raise ValueError(f"实体 {index} 的自动网格未通过连通性或体积检查。")
    nodes, elements, cell_m, volume_mm3 = mesh
    element_m, element_k = _hex_matrices(cell_m)
    mass, stiffness = _assemble(elements, element_m, element_k, nodes, 3)
    free = np.arange(mass.shape[0])
    freq, modes, residual = _modes(mass, stiffness, free, 6)
    return {"nodes": nodes, "elements": elements, "M": mass, "K": stiffness, "frequencies": freq, "modes": modes,
            "fixed_dofs": np.array([], dtype=int), "support_nodes": np.array([], dtype=int), "residual": residual,
            "source": {"step_solid": index, "cad_volume_mm3": volume_mm3,
                       "mesh_volume_mm3": float(len(elements)*np.prod(cell_m)*1e9),
                       "mesh_mass_kg": float(len(elements)*np.prod(cell_m)*MATERIAL["density_kg_m3"])}}


def _sparse_arrays(matrix, name):
    csr = matrix.tocsr()
    return {f"{name}_data": csr.data, f"{name}_indices": csr.indices,
            f"{name}_indptr": csr.indptr, f"{name}_shape": np.array(csr.shape)}


def _combine(parts):
    node_offsets = np.cumsum([0] + [len(part["nodes"]) for part in parts])
    dof_offsets = np.cumsum([0] + [part["M"].shape[0] for part in parts])
    frequencies = np.concatenate([part["frequencies"] for part in parts])
    order = np.argsort(frequencies, kind="stable")[:MODE_COUNT]
    mode_parts, mode_indices = np.divmod(order, MODE_COUNT)
    mode_shapes = np.zeros((dof_offsets[-1], len(order)))
    for column, (part, mode) in enumerate(zip(mode_parts, mode_indices)):
        mode_shapes[dof_offsets[part]:dof_offsets[part+1], column] = parts[part]["modes"][:, mode]
    return {"nodes_m": np.vstack([part["nodes"] for part in parts]),
            "elements": np.vstack([part["elements"] + offset for part, offset in zip(parts, node_offsets)]),
            "node_part": np.repeat(np.arange(len(parts)), np.diff(node_offsets)),
            "element_part": np.repeat(np.arange(len(parts)), [len(part["elements"]) for part in parts]),
            "fixed_dofs": np.concatenate([part["fixed_dofs"] + offset for part, offset in zip(parts, dof_offsets)]),
            "support_nodes": np.concatenate([part["support_nodes"] + offset for part, offset in zip(parts, node_offsets)]),
            "modes_hz": frequencies[order], "mode_shapes": mode_shapes, "mode_part": mode_parts,
            **_sparse_arrays(sparse.block_diag([part["M"] for part in parts]), "M"),
            **_sparse_arrays(sparse.block_diag([part["K"] for part in parts]), "K")}


def _preview(model, mesh_type):
    elements = model["elements"]
    if mesh_type == "shaft-beam":
        edges = elements
    else:
        # Export boundary edges only for a small, informative lattice preview.
        faces = np.array([[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
        all_faces = elements[:, faces].reshape(-1, 4)
        _, face_indices, counts = np.unique(np.sort(all_faces, axis=1), axis=0, return_index=True, return_counts=True)
        boundary = all_faces[face_indices[counts == 1]]
        edges = np.unique(np.sort(boundary[:, [[0, 1], [1, 2], [2, 3], [3, 0]]].reshape(-1, 2), axis=1), axis=0)
    if len(edges) > 700:
        edges = edges[np.linspace(0, len(edges)-1, 700, dtype=int)]
    nodes = np.unique(edges)
    return {"points": model["nodes_m"][nodes].tolist(), "edges": np.searchsorted(nodes, edges).tolist(),
            "support_nodes": np.searchsorted(nodes, model["support_nodes"]).tolist(),
            "point_parts": model["node_part"][nodes].tolist()}


def _hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build_sketch_dynamics(receipt, output, *, job_folder=None, defer_runs=False):
    """Build M/K, DOF map and lowest elastic modes, with no interactive inputs."""
    step = Path(receipt["files"]["step"])
    specification = receipt.get("spec") or {}
    parts = specification.get("parts", [])
    shafts = [part for part in parts if part["name"] in SHAFT_NAMES and part["operation"] in {"cylinder", "tube"}
              and not part.get("cuts") and all(abs(angle) < 1e-9 for angle in part["rotation"])]
    shaft_workflow = receipt.get("workflow") in {"axial_assembly", "engine_structure", "rotating_machine"}
    assumptions = ["尺寸取自当前生成的概念 CAD（mm 转 m），图像未确认的尺寸沿用概念 CAD 假设。",
                   "材料统一采用概念钢材：E=206 GPa、ρ=7850 kg/m³、ν=0.30。",
                   "计算零转速下的线性无阻尼模态；模型采用 M、K，C 与转速耦合项取零。"]
    family = (receipt.get("machine") or {}).get("family")
    if shaft_workflow and not shafts and family in {"flywheel", "v_belt_pulley", "pin_coupling"}:
        from .transmission import keyed_beam
        beam = keyed_beam(parts, family)
        if beam:
            shafts = [beam]
            assumptions.append("平键按旋转附件计，轴采用公称截面刚度，按开槽后的实体体积均布轴质量。")
            if len(beam["beam_members"]) > 1:
                assumptions.append("两根对接轴按等效连续梁连接，间隙不增加总质量，未求解弹性套柔度和扭振。")
    if shaft_workflow and shafts:
        model_type, dof_order = "shaft-beam", ["x_m", "slope_x_rad", "y_m", "slope_y_rad"]
        from .rotor_assembly import shaft_layouts
        layouts, audit = shaft_layouts(receipt, shafts, MATERIAL["density_kg_m3"])
        built = []
        for shaft in shafts:
            layout = layouts[shaft["name"]]
            coarse_modes = _shaft(shaft, 16, layout)["frequencies"]
            part = _shaft(shaft, 32, layout)
            part["source"]["first_six_mesh_refinement_max_relative_delta"] = float(
                max(abs(coarse_modes-part["frequencies"])/part["frequencies"]))
            built.append(part)
        assumptions += ["两节点 Timoshenko 梁按轴肩分段。径向简支取轴承内圈中心，缺失时假定在轴端。",
                        "盘、动叶等旋转附件采用周向平均的质量和惯量，轴向偏置按刚臂计入。机匣和静叶不进入轴系。",
                        ("多轴各自简支，轴属按装配清单指定。按共用转速独立求解，未耦合轴间支承。" if family=="civil_turbofan" else
           "多轴各自简支，按共用转速独立求解。压气机与涡轮按轴向覆盖区间估计轴属，未耦合轴间支承。")]
        if audit["unresolved_count"]:
            assumptions.append(f'{audit["unresolved_count"]} 个实体归属或重叠范围未确定，未计入。详见零件去向表。')
        if audit["source"] != "CAD B-rep":
            assumptions.append("旧版数据采用清单体积与预览网格惯量，缺少清单时仅保留主轴。")
    else:
        import cadquery as cq

        model_type, dof_order = "solid-hex8", ["x_m", "y_m", "z_m"]
        shapes = cq.importers.importStep(str(step)).solids().vals()
        if not shapes:
            raise ValueError("生成的 STEP 中没有可离散的实体。")
        if len(shapes) > 12:
            raise ValueError("当前草图包含超过 12 个独立实体，且未识别到适用的轴系，超出自动实体模型范围。")
        divisions = 14 if len(shapes) <= 3 else 9
        built = [_solid(shape, index+1, divisions) for index, shape in enumerate(shapes)]
        assumptions += ["STEP 实体采用非贴体八节点六面体网格；曲面、薄壁与小孔的分辨率受自动网格限制。",
                        "各个 STEP 实体采用自由边界与独立自由度；忽略实体间接触，展示时略去刚体模态。"]
    model = _combine(built)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    model_path, report_path = output/"dynamic-model.npz", output/"dynamic-report.json"
    if model_type == "shaft-beam":
        for key in ("disk_polar_kg_m2","disk_diametral_kg_m2","disk_mass_kg","outer_radii_m"):
            model[key] = np.concatenate([part[key] for part in built])
    np.savez_compressed(model_path, **model, dof_order=np.array(dof_order))

    report = {
        "status": "complete", "model_type": model_type, "node_count": len(model["nodes_m"]),
        "element_count": len(model["elements"]), "dof_count": len(model["nodes_m"])*len(dof_order),
        "free_dof_count": len(model["nodes_m"])*len(dof_order)-len(model["fixed_dofs"]),
        "modes_hz": model["modes_hz"].tolist(), "assumptions": assumptions, "material": MATERIAL,
        "dof_order": dof_order, "equation": "M qdd + K q = 0", "units": "SI",
        "components": [part["source"] for part in built], "mode_part": model["mode_part"].tolist(),
        "modal_residual_max": max(part["residual"] for part in built), "engineering_verified": False,
        "source_step_sha256": _hash_file(step),
        "source_job_id": job_folder.name if job_folder else None,
        "conditions": {"rotational_speed_rpm": 0, "damping": "zero", "external_load": "none",
                       "boundary": "simply-supported-sides" if model_type == "shaft-beam" else "free-free"},
        "matrix_format": "CSR: {M,K}_{data,indices,indptr,shape}; DOFs indexed by node then dof_order",
        "dof_mapping": "Node, element, part and DOF indices are zero-based. Fixed DOFs remain in M and K; remove their rows and columns before solving. Mode shapes are mass normalized, with zeros at fixed DOFs.",
        "mesh_preview": _preview(model, model_type),
        "message": "已按当前概念几何生成有限元动力学模型",
    }
    if model_type == "shaft-beam":
        from .load_path import support_loads
        paths = receipt.get("load_paths") or (receipt.get("machine") or {}).get("load_paths", [])
        if paths:
            report["load_paths"] = support_loads(built,paths)
            assumptions.append("自重工况另外求解，按 −Y 方向 9.80665 m/s²，反力为支承对轴的作用力。静件按刚性传力路径表示，未求机匣变形或各支板分载。")
        audit["source_step_sha256"] = report["source_step_sha256"]
        (output/"rotor-parts.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        report["rotor_parts"] = {key:value for key,value in audit.items() if key != "solids"}
        if defer_runs:
            report["analyses"] = {name: {"status":"pending"} for name in ("studies","runup","transient")}
        else:
            from .automatic_runs import run_analyses
            report["analyses"] = run_analyses(receipt, model_path, output)
    if job_folder:
        upload = job_folder/"uploaded-sketch"
        if not upload.exists() and (job_folder/"source.dxf").is_file():
            upload = job_folder/"source.dxf"
        if upload.is_file() and upload.resolve().is_relative_to(job_folder.resolve()):
            report["source_uploaded_sketch_sha256"] = _hash_file(upload)
    temporary_report = report_path.with_suffix(".tmp")
    temporary_report.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary_report.replace(report_path)
    return report


def main():
    import sys

    receipt_path, output = map(Path, sys.argv[1:])
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        import os
        build_sketch_dynamics(receipt, output, job_folder=receipt_path.parent,
                              defer_runs=os.environ.get("MAKE3D_DEFER_RUNS")=="1")
    except Exception as error:
        message = str(error) if isinstance(error, ValueError) else "有限元网格生成或模态求解失败，请查看本地计算记录。"
        (output/"dynamic-error.json").write_text(json.dumps({"message": message}, ensure_ascii=False), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
