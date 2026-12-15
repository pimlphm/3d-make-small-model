"""Steady synchronous unbalance sweep for a stationary concept shaft FE model."""

from functools import lru_cache
import math
from zipfile import ZipFile

import numpy as np
from scipy import linalg, sparse


RPM_CEILING = 24_000
FAN_TIP_PREVIEW_M_S = 350.0
ECCENTRICITY_M = 1e-6
DAMPING_RATIO = 0.02
RAD_PER_SECOND_PER_RPM = 2 * math.pi / 60
SHAFT_DOFS = ("x_m", "slope_x_rad", "y_m", "slope_y_rad")
_FAMILY_PREVIEW_RPM = {
    "steam_turbine": (3000, "蒸汽轮机概念扫速"),
    "turbocharger": (60000, "增压器概念扫速"),
    "crossflow_fan": (1200, "贯流风机概念扫速"),
    "centrifugal_blower": (2900, "离心鼓风机概念扫速"),
    "flywheel": (1500, "飞轮概念扫速"),
    "v_belt_pulley": (1800, "带轮概念扫速"),
    "pin_coupling": (1500, "联轴器等效轴概念扫速"),
    "radial_impeller": (3000, "径向叶轮概念工况"),
    "centrifugal_pump": (2900, "离心泵概念工况，参考 KSB Etanorm 样本"),
    "electric_motor": (1500, "电动机概念工况，参考 50 Hz 四极电机同步转速"),
    "axial_fan": (1050, "轴流风机概念工况，参考美国能源部风筒式风机手册"),
    "industrial_gas_turbine": (3000, "工业燃气轮机概念工况"),
    "disc_rotor": (6000, "轴盘转子概念扫速范围"),
    "stepped_shaft": (6000, "阶梯轴概念扫速范围"),
    "gas_turbine_rotor": (3000, "燃气轮机转子概念工况"),
    "centrifugal_compressor": (6000, "单级离心压缩机概念工况"),
}


def fan_geometry(spec):
    """Return the first valid generated fan row's CAD tip radius and blade count."""
    parts=(spec or {}).get("parts", [])
    # Two banks share the same blade-passing frequency. Use the compressor
    # wheel for the turbocharger. Do not mix its vanes with the hot wheel.
    for prefix in ("cage_a_blade_", "impeller_blade_", "compressor_blade_"):
        blades=[p for p in parts if p.get("operation")=="extrude" and p.get("name","").startswith(prefix)]
        if len(blades)>=3:
            radius=max(math.hypot(x,y) for x,y in blades[0]["parameters"]["polygon"])
            return radius/1000,len(blades)
    for part in parts:
        parameters = part.get("parameters", {})
        if part.get("operation") == "radial_blade_row" or (part.get("operation") in {"blade_row", "airfoil_blade_row", "profiled_blade_row"}
                and (part.get("name") == "fan_rotor" or parameters.get("family") == "fan")):
            radius_mm = parameters.get("tip_radius")
            count = parameters.get("count")
            if isinstance(radius_mm, (int, float)) and math.isfinite(radius_mm) and radius_mm > 0:
                return radius_mm / 1000, count if type(count) is int and count >= 2 else None
    return None, None


def preview_speed_range(fan_radius=None, *, machine_family=None):
    """Shared virtual-test limit and provenance; unknown families retain the legacy range."""
    family_speed = _FAMILY_PREVIEW_RPM.get(machine_family)
    if family_speed:
        ceiling, reason = family_speed
        basis = f"{reason}，演示上界 {ceiling:,} rpm"
    else:
        ceiling, basis = RPM_CEILING, f"{RPM_CEILING:,} rpm 计算预览上界"
    if fan_radius:
        tip_speed_limit = max(1, math.floor(FAN_TIP_PREVIEW_M_S / (RAD_PER_SECOND_PER_RPM * fan_radius)))
        ceiling = min(ceiling, tip_speed_limit)
        basis = (f"{basis}与 350 m/s 名义叶尖线速度对应转速取较小值" if family_speed
                 else "350 m/s 名义叶尖速度与 24,000 rpm 预览上界取较小值")
    return ceiling, basis


def _read_shaft(path):
    with ZipFile(path) as archive:
        if sum(member.file_size for member in archive.infolist()) > 16 * 1024**2:
            raise ValueError("轴系有限元数据超过预览容量。")
    with np.load(path, allow_pickle=False) as data:
        nodes = data["nodes_m"]
        parts = data["node_part"]
        fixed = data["fixed_dofs"]
        supports = data["support_nodes"]
        if (tuple(data["dof_order"]) != SHAFT_DOFS or not 3 <= len(nodes) <= 128
                or nodes.shape != (len(nodes), 3) or not np.all(np.isfinite(nodes))
                or parts.shape != (len(nodes),) or parts.dtype.kind not in "iu"
                or fixed.ndim != 1 or fixed.dtype.kind not in "iu"
                or supports.ndim != 1 or supports.dtype.kind not in "iu"
                or np.any(fixed < 0) or np.any(fixed >= len(nodes) * 4)
                or np.any(supports < 0) or np.any(supports >= len(nodes))):
            raise ValueError("轴系有限元文件的节点或自由度映射不完整。")
        size = len(nodes) * 4
        matrices = []
        for name in ("M", "K"):
            if tuple(data[f"{name}_shape"]) != (size, size):
                raise ValueError("轴系有限元矩阵与自由度数量不一致。")
            matrix = sparse.csr_matrix((data[f"{name}_data"], data[f"{name}_indices"], data[f"{name}_indptr"]),
                                       shape=(size, size))
            matrix.check_format(full_check=True)
            dense = matrix.toarray()
            if not np.all(np.isfinite(dense)) or not np.allclose(dense, dense.T, rtol=1e-9, atol=1e-8):
                raise ValueError("轴系质量或刚度矩阵未通过有限性或对称性检查。")
            matrices.append(dense)
    return nodes, parts, fixed, supports, *matrices


def _midspan_unbalance(nodes, parts, mass, free):
    force_per_speed_squared = np.zeros(len(nodes) * 4, dtype=complex)
    shafts = []
    for part in np.unique(parts):
        node_ids = np.flatnonzero(parts == part)
        candidates = node_ids[np.isin(4 * node_ids, free) & np.isin(4 * node_ids + 2, free)]
        if not candidates.size:
            raise ValueError("轴系没有可用于不平衡加载的横向节点。")
        midspan = (nodes[node_ids, 2].min() + nodes[node_ids, 2].max()) / 2
        node = int(candidates[np.argmin(np.abs(nodes[candidates, 2] - midspan))])
        x_dofs = 4 * node_ids
        shaft_mass = float(mass[np.ix_(x_dofs, x_dofs)].sum())
        if shaft_mass <= 0:
            raise ValueError("轴系平动质量无效。")
        unbalance = shaft_mass * ECCENTRICITY_M
        force_per_speed_squared[[4 * node, 4 * node + 2]] = [unbalance, -1j * unbalance]
        shafts.append({"mesh_part": int(part), "mass_kg": shaft_mass,
                       "unbalance_kg_m": unbalance, "node": node, "station_m": float(nodes[node, 2])})
    return force_per_speed_squared[free], shafts


def _rpm_samples(natural, modal_force, translation_modes, ceiling):
    """Use a uniform baseline and sample the most strongly excited pole neighborhoods densely."""
    baseline = np.linspace(0, ceiling, 121)
    pole_rpm = natural / RAD_PER_SECOND_PER_RPM
    residue = np.max(np.abs(translation_modes), axis=0) * np.abs(modal_force)
    strongest_first = np.argsort(-residue, kind="stable")
    centers = []
    for index in strongest_first:
        center = pole_rpm[index]
        if center > 1.08 * ceiling or residue[index] <= 0:
            continue
        if all(abs(center - previous) > 0.1 * DAMPING_RATIO * center for previous in centers):
            centers.append(center)
        if len(centers) == 12:
            break
    neighborhoods = np.asarray(centers)[:, None] * (1 + DAMPING_RATIO * np.linspace(-4, 4, 25))
    candidates = np.r_[baseline, neighborhoods.ravel()]
    return np.unique(np.round(candidates[(candidates >= 0) & (candidates <= ceiling)], 6))


def _orbit_radius(x, y):
    """Semimajor axis of Re((x,y) exp(iφ)), preserving relative phase between the planes."""
    cos_norm = x.real**2 + y.real**2
    sin_norm = x.imag**2 + y.imag**2
    dot = x.real*x.imag + y.real*y.imag
    return np.sqrt((cos_norm + sin_norm + np.hypot(cos_norm - sin_norm, 2*dot)) / 2)


@lru_cache(maxsize=4)
def _solve(path, _file_version, fan_radius, fan_blades, machine_family, ceiling, speed_basis):
    nodes, parts, fixed, supports, mass, stiffness = _read_shaft(path)
    axial_span = float(np.ptp(nodes[:, 2]))
    if axial_span <= 0:
        raise ValueError("轴系网格缺少有效轴向跨度。")
    free = np.setdiff1d(np.arange(len(mass)), fixed)
    reduced_m, reduced_k = mass[np.ix_(free, free)], stiffness[np.ix_(free, free)]
    eigenvalues, mode_shapes = linalg.eigh(reduced_k, reduced_m)
    if np.any(eigenvalues <= 0):
        raise ValueError("轴系简支模型存在未约束或非正刚度模态。")
    natural = np.sqrt(eigenvalues)
    force, shafts = _midspan_unbalance(nodes, parts, mass, free)
    modal_force = mode_shapes.T @ force
    radial_dofs = free % 2 == 0
    rpm = _rpm_samples(natural, modal_force, mode_shapes[radial_dofs], ceiling)
    speed = rpm[:, None] * RAD_PER_SECOND_PER_RPM
    omega_squared = speed**2
    viscous = 2j * DAMPING_RATIO * speed * natural
    modal_q = omega_squared * modal_force / (eigenvalues - omega_squared + viscous)
    q_free = modal_q @ mode_shapes.T

    # Reconstruct all free DOF forces and check the physical balance, including damping.
    spring = q_free @ reduced_k
    inertia = omega_squared * (q_free @ reduced_m)
    damper = (viscous * modal_q) @ (reduced_m @ mode_shapes).T
    excitation = omega_squared * force
    # Divide moments by the axial span so that the residual compares forces in common units.
    force_scaling = np.where(radial_dofs, 1.0, 1 / axial_span)
    numerator = np.linalg.norm((spring - inertia + damper - excitation) * force_scaling, axis=1)
    scale = sum(np.linalg.norm(term * force_scaling, axis=1) for term in (spring, inertia, damper, excitation))
    residual = float(np.max(np.divide(numerator, scale, out=np.zeros_like(numerator), where=scale > 0)))
    if not math.isfinite(residual) or residual > 1e-6 or not np.all(np.isfinite(q_free)):
        raise ValueError("升速响应未通过有限性或横向平衡残差检查。")

    q = np.zeros((len(rpm), len(mass)), dtype=complex)
    q[:, free] = q_free
    x, y = q[:, 0::4], q[:, 2::4]
    probe_nodes = np.array([shaft["node"] for shaft in shafts])
    candidates_um = _orbit_radius(x[:, probe_nodes], y[:, probe_nodes]) * 1e6
    sample, probe_index = np.unravel_index(np.argmax(candidates_um), candidates_um.shape)
    probe = int(probe_nodes[probe_index])
    tip_speed = ceiling * RAD_PER_SECOND_PER_RPM * fan_radius if fan_radius else None
    return {
        "status": "complete", "model_type": "shaft-beam", "rpm": rpm.tolist(),
        "probe_um": candidates_um[:, probe_index].tolist(), "stations_m": nodes[:, 2].tolist(),
        "mesh_parts": parts.tolist(), "support_nodes": supports.tolist(),
        "samples": [{"x_real_m": u.real.tolist(), "x_imag_m": u.imag.tolist(),
                     "y_real_m": v.real.tolist(), "y_imag_m": v.imag.tolist()} for u, v in zip(x, y)],
        "summary": {"peak_rpm": float(rpm[sample]), "peak_um": float(candidates_um[sample, probe_index]),
                    "max_rpm": ceiling, "first_natural_hz": float(natural[0] / (2 * math.pi)),
                    "mass_kg": sum(shaft["mass_kg"] for shaft in shafts),
                    "unbalance_kg_m": shafts[probe_index]["unbalance_kg_m"], "damping_ratio": DAMPING_RATIO,
                    "probe_node": probe, "probe_station_m": float(nodes[probe, 2]),
                    "max_balance_residual": residual, "evaluation": "quasi-steady-synchronous-unbalance",
                    "fan_tip_radius_m": fan_radius, "fan_tip_speed_m_s": tip_speed, "fan_blades": fan_blades,
                    "blade_passing_hz": ceiling * fan_blades / 60 if fan_blades else None,
                    "machine_family": machine_family, "speed_range_basis": speed_basis,
                    "engineering_verified": False},
        "assumptions": ["沿用轴系 M、K 与径向简支，采用各阶 2% 模态阻尼。此对照扫频忽略陀螺项。",
                        "各根轴在近中点施加 1 μm 等效偏心，按该轴质量计算 1× 不平衡力 UΩ²。各轴独立，使用相同演示转速。",
                        "曲线采用峰值最大的中点作为固定测点，幅值为该测点的轨迹长半轴。扫速峰值取已求解采样点。",
                        "逐转速计算稳态响应，动画演示其升速变化。计算范围限于轴体横向运动，包含简支与默认阻尼假设。",
                        f"转速范围依据为{speed_basis}。设备额定转速以实际铭牌或规格为准。",
                        "叶尖速度和叶片通过频率是按 CAD 几何计算的运动学值。"],
        "equation": "(K - Ω²M + iΩC) q̂ = Ω²U, u(φ)=Re(q̂ e^(iφ))",
        "shafts": shafts,
    }


def solve_runup(path, spec, *, machine_family=None):
    # Include the on-disk version so regenerating a model cannot reuse a previous sweep.
    stamp = path.stat()
    fan_radius, fan_blades = fan_geometry(spec)
    ceiling, basis = preview_speed_range(fan_radius, machine_family=machine_family)
    return _solve(path, (stamp.st_mtime_ns, stamp.st_size), fan_radius, fan_blades, machine_family, ceiling, basis)
