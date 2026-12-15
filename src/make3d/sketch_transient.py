"""Time-domain virtual run of constrained sketch-derived finite-element shafts."""

from functools import lru_cache
import hashlib
import math
from pathlib import Path
from uuid import uuid4

import numpy as np
from scipy import linalg, signal

from .sketch_runup import (DAMPING_RATIO, ECCENTRICITY_M, RAD_PER_SECOND_PER_RPM,
                           _midspan_unbalance, _read_shaft, fan_geometry, preview_speed_range)


PREVIEW_RATE_HZ = 256
RMS_WINDOW_S = 0.1
STAGES = (
    ("startup", "启动", 0.0, 0.75, 0.0, 0.15),
    ("ramp-up", "升速", 0.75, 4.25, 0.15, 1.0),
    ("steady", "稳速", 4.25, 5.75, 1.0, 1.0),
    ("ramp-down", "降速", 5.75, 9.0, 1.0, 0.0),
    ("settle", "停转衰减", 9.0, 10.5, 0.0, 0.0),
)
DURATION_S = STAGES[-1][3]


def speed_schedule(time_s, maximum_rpm):
    """Prescribed smooth angular velocity, angular acceleration and integrated phase."""
    time_s = np.asarray(time_s, dtype=float)
    if (not np.isfinite(maximum_rpm) or maximum_rpm <= 0 or
            not np.all(np.isfinite(time_s) & (time_s >= 0) & (time_s <= DURATION_S))):
        raise ValueError("虚拟试车时间或转速超出计算范围。")
    rpm = np.empty_like(time_s)
    alpha = np.empty_like(time_s)
    phase = np.empty_like(time_s)
    offset = 0.0
    stages = []
    for stage_id, label, start, end, low, high in STAGES:
        interval = end - start
        speed_start = low * maximum_rpm
        speed_end = high * maximum_rpm
        change = speed_end - speed_start
        mask = (time_s >= start) & (time_s <= end)
        u = (time_s[mask] - start) / interval
        rpm[mask] = speed_start + change * u**2 * (3 - 2*u)
        alpha[mask] = (6*u*(1-u) * change / interval) * RAD_PER_SECOND_PER_RPM
        phase[mask] = offset + (speed_start * u + change * u**3 * (1-u/2)) * interval * RAD_PER_SECOND_PER_RPM
        offset += (speed_start + speed_end) * interval / 2 * RAD_PER_SECOND_PER_RPM
        stages.append({"id": stage_id, "label": label, "start_s": start, "end_s": end,
                       "start_rpm": speed_start, "end_rpm": speed_end})
    return stages, rpm, rpm * RAD_PER_SECOND_PER_RPM, alpha, phase


def _oscillator(load, omega_n, dt):
    """Exact zero-state, first-order-hold modal oscillator, using one complex pole."""
    gamma = DAMPING_RATIO * omega_n
    beta = omega_n * math.sqrt(1-DAMPING_RATIO**2)
    pole_dt = complex(-gamma, beta) * dt
    pole = np.exp(pole_dt)
    if abs(pole_dt) < 1e-3:
        # Expansions of int_0^1 v*exp(v*z)dv and int_0^1 (1-v)*exp(v*z)dv.
        z = pole_dt
        previous = dt * (1/2 + z/3 + z*z/8 + z**3/30 + z**4/144)
        current = dt * (1/2 + z/6 + z*z/24 + z**3/120 + z**4/720)
    else:
        phi1 = np.expm1(pole_dt) / pole_dt
        previous = dt * (pole - phi1) / pole_dt
        current = dt * (phi1 - 1) / pole_dt
    # z = qdot + (gamma + i*beta)*q. Its first step is exactly zero even for a nonzero first load sample.
    z, _ = signal.lfilter([current, previous], [1, -pole], load, zi=[-current * load[0]])
    displacement = z.imag / beta
    return displacement, z.real - gamma * displacement


def _probe_locations(nodes, parts, loads, free):
    probes = []
    for shaft, load in enumerate(loads, 1):
        component = load["mesh_part"]
        candidates = np.flatnonzero(parts == component)
        candidates = candidates[np.isin(4*candidates, free) & np.isin(4*candidates+2, free)]
        quarter = np.quantile(nodes[candidates, 2], .25)
        first = int(candidates[np.argmin(abs(nodes[candidates, 2] - quarter))])
        for name, label, node in (("mid", "中部", load["node"]), ("quarter", "轴向约四分之一", first)):
            if name == "quarter" and first == load["node"]:
                continue
            probes.append({"id": f"shaft-{shaft}-{name}", "node": node, "mesh_part": component,
                           "station_m": float(nodes[node, 2]), "label": f"轴 {shaft} {label}虚拟测点"})
    return probes


def _rms(x, y, samples):
    energy = np.concatenate((np.zeros((1, x.shape[1])), np.cumsum(x*x + y*y, axis=0)))
    stop = np.arange(1, len(energy))
    start = np.maximum(0, stop - samples)
    return np.sqrt(np.maximum(0, (energy[stop] - energy[start]) / (stop-start)[:, None]))


def _refinement_error(fine, coarse, block):
    dx = fine[::2, :block] - coarse[:, :block]
    dy = fine[::2, block:] - coarse[:, block:]
    scale = np.hypot(fine[:, :block], fine[:, block:]).max()
    return float(np.hypot(dx, dy).max() / scale) if scale else 0.0


def _residual(q, v, a, basis, natural, mass, stiffness, forces, force_scale):
    spring = (q @ basis.T) @ stiffness
    inertia = (a @ basis.T) @ mass
    damper = (v * (2*DAMPING_RATIO*natural)) @ (mass @ basis).T
    imbalance = (spring + inertia + damper - forces) * force_scale
    amplitudes = sum(np.linalg.norm(term * force_scale, axis=1) for term in (spring, inertia, damper, forces))
    return float(np.divide(np.linalg.norm(imbalance, axis=1), amplitudes,
                           where=amplitudes > 0, out=np.zeros(len(amplitudes))).max())


def _list(data, scale=1):
    # Store browser preview values at useful numeric precision. The NPZ retains full precision.
    return np.round(data*scale, 8).tolist()


def _solve(path, fan_radius, fan_blades, machine_family, ceiling, speed_basis):
    nodes, parts, fixed, supports, mass, stiffness = _read_shaft(path)
    span = float(np.ptp(nodes[:, 2]))
    if span <= 0:
        raise ValueError("轴系网格缺少有效轴向跨度。")
    free = np.setdiff1d(np.arange(len(mass)), fixed)
    reduced_m, reduced_k = mass[np.ix_(free, free)], stiffness[np.ix_(free, free)]
    eigenvalues, basis = linalg.eigh(reduced_k, reduced_m)
    if np.any(eigenvalues <= 0):
        raise ValueError("虚拟试车要求已约束且刚度为正的轴系模型。")
    natural = np.sqrt(eigenvalues)
    force_template, loads = _midspan_unbalance(nodes, parts, mass, free)
    probes = _probe_locations(nodes, parts, loads, free)
    block = len(probes)
    node_ids = np.array([probe["node"] for probe in probes])
    probe_dofs = np.r_[4*node_ids, 4*node_ids+2]
    probe_basis = basis[np.searchsorted(free, probe_dofs)]

    stride = max(16, math.ceil(32 * (ceiling/60) / PREVIEW_RATE_HZ))
    rate = PREVIEW_RATE_HZ * stride
    time_s = np.arange(round(DURATION_S * rate) + 1) / rate
    stages, rpm, omega, alpha, phase = speed_schedule(time_s, ceiling)
    exciter_x = omega**2*np.cos(phase) + alpha*np.sin(phase)
    exciter_y = omega**2*np.sin(phase) - alpha*np.cos(phase)
    fx, fy = force_template.real, -force_template.imag
    modal_x, modal_y = basis.T @ fx, basis.T @ fy

    pick = slice(None, None, stride)
    lowpass = signal.firwin(48*stride+1, .91/stride, window=("kaiser", 8.0))
    with np.load(path, allow_pickle=False) as model:
        gyro = "disk_polar_kg_m2" in model or "disk_diametral_kg_m2" in model
    if gyro:
        from .gyro_transient import integrate_gyroscopic
        high_q, high_v, coarse_q, animation_q, residual, integration_rates = integrate_gyroscopic(
            path, nodes, parts, mass, stiffness, free, probes, loads, rate, stride,
            lowpass, speed_schedule, ceiling, DURATION_S)
    else:
        animation_modes = np.empty((len(time_s[pick]), len(natural)))
        high_q = np.zeros((len(time_s), 2*block))
        high_v = np.zeros_like(high_q)
        coarse_q = np.zeros((len(time_s[::2]), 2*block))
        check = np.rint(np.linspace(0, len(time_s)-1, 129)).astype(int)
        audit_q, audit_v, audit_a = (np.empty((len(check), len(natural))) for _ in range(3))
        for i, frequency in enumerate(natural):
            force = modal_x[i]*exciter_x + modal_y[i]*exciter_y
            q, v = _oscillator(force, frequency, 1/rate)
            coarse, _ = _oscillator(force[::2], frequency, 2/rate)
            high_q += q[:, None] * probe_basis[:, i]
            high_v += v[:, None] * probe_basis[:, i]
            coarse_q += coarse[:, None] * probe_basis[:, i]
            animation_modes[:, i] = signal.resample_poly(q, 1, stride, window=lowpass)
            audit_q[:, i], audit_v[:, i] = q[check], v[check]
            audit_a[:, i] = force[check] - 2*DAMPING_RATIO*frequency*v[check] - eigenvalues[i]*q[check]

        animation_q = np.zeros((len(time_s[pick]), len(mass)))
        animation_q[:, free] = animation_modes @ basis.T
        forces = exciter_x[check, None]*fx + exciter_y[check, None]*fy
        force_scale = np.where(free % 2 == 0, 1.0, 1/span)
        residual = _residual(audit_q, audit_v, audit_a, basis, natural, reduced_m, reduced_k, forces, force_scale)
    preview_probe = animation_q[:, probe_dofs]
    preview_velocity = signal.resample_poly(high_v, 1, stride, window=lowpass, axis=0)
    x, y = high_q[:, :block], high_q[:, block:]
    vx, vy = high_v[:, :block], high_v[:, block:]
    samples = round(RMS_WINDOW_S*rate)
    displacement_rms = _rms(x, y, samples)
    velocity_rms = _rms(vx, vy, samples)

    refinement = _refinement_error(high_q, coarse_q, block)
    if not math.isfinite(residual) or residual > 1e-6 or not math.isfinite(refinement) or refinement > .02:
        raise ValueError("虚拟试车未通过平衡残差或半步长对照检查。")

    radius = np.hypot(x, y)
    peak_i, peak_probe = np.unravel_index(radius.argmax(), radius.shape)
    rms_i, rms_probe = np.unravel_index(displacement_rms.argmax(), displacement_rms.shape)
    peak_shaft = next(load for load in loads if load["mesh_part"] == probes[peak_probe]["mesh_part"])
    tip = ceiling * RAD_PER_SECOND_PER_RPM * fan_radius if fan_radius else None
    with path.open("rb") as stream:
        source_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    ax, ay = animation_q[:, 0::4], animation_q[:, 2::4]
    summary = {"duration_s": DURATION_S, "peak_s": float(time_s[peak_i]), "peak_rpm": float(rpm[peak_i]),
               "peak_um": float(radius[peak_i, peak_probe]*1e6), "peak_probe_id": probes[peak_probe]["id"],
               "peak_rms_um": float(displacement_rms[rms_i, rms_probe]*1e6), "peak_rms_s": float(time_s[rms_i]),
               "peak_rms_rpm": float(rpm[rms_i]), "peak_rms_probe_id": probes[rms_probe]["id"],
               "max_rpm": ceiling, "machine_family": machine_family, "speed_range_basis": speed_basis,
               "fan_tip_radius_m": fan_radius, "fan_tip_speed_m_s": tip,
               "fan_blades": fan_blades, "blade_passing_hz": ceiling * fan_blades / 60 if fan_blades else None,
               "sample_rate_hz": rate, "preview_rate_hz": PREVIEW_RATE_HZ, "rms_window_s": samples/rate,
               "damping_ratio": DAMPING_RATIO, "eccentricity_m": ECCENTRICITY_M, "first_natural_hz": float(natural[0]/(2*math.pi)),
               "modes_count": len(natural), "max_balance_residual": residual,
               "time_step_refinement_relative": refinement, "engineering_verified": False,
               "probe_mass_kg": peak_shaft["mass_kg"],
               "source_model_sha256": source_sha, "evaluation": "time-dependent-modal-foh"}
    preview = {"time_s": _list(time_s[pick]), "rpm": _list(rpm[pick]), "phase_rad": _list(phase[pick]),
               "probes": {probe["id"]: {"x_um": _list(preview_probe[:, j], 1e6), "y_um": _list(preview_probe[:, j+block], 1e6),
                                        "vx_mm_s": _list(preview_velocity[:, j], 1e3), "vy_mm_s": _list(preview_velocity[:, j+block], 1e3),
                                        "disp_rms_um": _list(displacement_rms[pick, j], 1e6),
                                        "velocity_rms_mm_s": _list(velocity_rms[pick, j], 1e3)}
                          for j, probe in enumerate(probes)}}
    result = {"status": "complete", "model_type": "shaft-beam", "stages": stages, "summary": summary,
              "probes": probes, "loads": loads, "source_model_sha256": source_sha,
              "timeline": preview,
              "animation": {"time_s": preview["time_s"], "nodes_m": nodes.tolist(), "stations_m": nodes[:, 2].tolist(),
                            "mesh_parts": parts.tolist(), "support_nodes": supports.tolist(),
                            "node_ids": np.arange(len(nodes)).tolist(), "sample_rate_hz": PREVIEW_RATE_HZ,
                            "nyquist_hz": PREVIEW_RATE_HZ/2, "max_deflection_um": float(np.hypot(ax, ay).max()*1e6),
                            "x_um": _list(ax, 1e6), "y_um": _list(ay, 1e6)},
              "assumptions": ["处于同一虚拟转速日程的各轴仅使用当前有限元模型已组装的自由度及约束。简化轴模型保持既有径向简支。",
                              "轴体从静止开始。各轴按模型质量和 1 μm 等效残余偏心生成中部旋转力，同时计算径向和切向分量。",
                              "保留约束消元之后的全部模态，各阶黏性阻尼比取 2%。启停时程忽略陀螺项，刚度、质量及支承不随转速调整。",
                              "预设 10.5 s 演示工况含启动、升速、稳速、降速和停转衰减。画面响应由给定转速历程的时程计算生成。",
                              f"转速范围依据为{speed_basis}。设备额定转速以实际铭牌或规格为准。",
                              "按高采样率计算过去约 0.1 s 的径向 RMS。界面瞬时位移及速度为 256 Hz 抗混叠预览，工程复核载入完整虚拟测点数据。",
                              "此模型覆盖轴体横向运动。初始装配材料、支承和不平衡量均为概念假设，叶尖速度与通过频率采用名义几何运动学。"],
              "equation": "M q̈ + C q̇ + K q = F(t); Fx=U(Ω²cosφ+Ω̇sinφ), Fy=U(Ω²sinφ−Ω̇cosφ), φ=∫Ωdt"}
    if gyro:
        summary.update(evaluation="gyroscopic-implicit-trapezoidal", gyroscopic=True,
                       integration_rates_hz=integration_rates,
                       residual_scope="trapezoidal-momentum-full-free-dofs-129-intervals")
        result["assumptions"][2] = "保留全部自由度，静止模态阻尼比 2%，计入轴和盘的时变陀螺项。按各轴同步交点细分积分步长，比较两种步长下的测点位移。"
        result["equation"] = result["equation"].replace("C q̇", "(C + Ω(t) G) q̇")
    archive = {"time_s": time_s, "rpm": rpm, "omega_rad_s": omega, "alpha_rad_s2": alpha, "phase_rad": phase,
               "probe_ids": np.array([probe["id"] for probe in probes]), "probe_nodes": node_ids,
               "probe_x_m": x, "probe_y_m": y, "probe_vx_m_s": vx, "probe_vy_m_s": vy,
               "probe_disp_rms_m": displacement_rms, "probe_velocity_rms_m_s": velocity_rms,
               "sample_rate_hz": rate, "rms_window_samples": samples, "damping_ratio": DAMPING_RATIO,
               "machine_family": machine_family or "", "max_rpm": ceiling, "speed_range_basis": speed_basis,
               "eccentricity_m": ECCENTRICITY_M, "source_model_sha256": source_sha}
    if gyro:
        archive.update(gyroscopic=True, integration_rates_hz=np.array(integration_rates))
    return result, archive


@lru_cache(maxsize=2)
def _simulate(path, _source_version, fan_radius, fan_blades, machine_family, ceiling, speed_basis):
    return _solve(path, fan_radius, fan_blades, machine_family, ceiling, speed_basis)


def solve_transient(matrix_path, spec, *, probe_file=None, machine_family=None):
    """Use the supplied job's original finite-element model. Optionally save its virtual probe samples."""
    path = Path(matrix_path)
    stamp = path.stat()
    version = stamp.st_mtime_ns, stamp.st_ctime_ns, stamp.st_size, stamp.st_ino
    fan_radius, fan_blades = fan_geometry(spec)
    ceiling, basis = preview_speed_range(fan_radius, machine_family=machine_family)
    result, archive = _simulate(path, version, fan_radius, fan_blades, machine_family, ceiling, basis)
    end = path.stat()
    if version != (end.st_mtime_ns, end.st_ctime_ns, end.st_size, end.st_ino):
        raise ValueError("用于计算的轴系有限元文件已变化，请重新运行虚拟试车。")
    if probe_file is not None:
        probe_file = Path(probe_file)
        tmp = probe_file.with_name(f".{probe_file.name}.{uuid4().hex}.tmp")
        try:
            with tmp.open("xb") as stream:
                np.savez_compressed(stream, **archive)
            tmp.replace(probe_file)
        finally:
            tmp.unlink(missing_ok=True)
    return result
