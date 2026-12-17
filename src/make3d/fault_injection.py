"""Steady-speed fault cases on the Studio shaft finite elements.

z = x + i*y, positive spin about +Z. The signed harmonic h satisfies
(K - (h*omega)^2 M + h*omega^2 J + i*h*omega C) Z_h = F_h.
Retain all unconstrained FE coordinates, both whirl directions and the
mean. Nonlinear contact is solved by alternating frequency and time domains.
No synthetic harmonics are appended to the resulting sensor histories.
"""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
from scipy import linalg

from .rotor_studies import _disk_inertia, _polar_block, _residual
from .sketch_runup import (DAMPING_RATIO, ECCENTRICITY_M, RAD_PER_SECOND_PER_RPM,
                           _midspan_unbalance, _read_shaft, fan_geometry, preview_speed_range)


LABELS = {"healthy": "健康基线", "unbalance": "转子不平衡",
          "misalignment": "联轴器不对中", "support": "支承退化", "rub": "局部碰摩"}
_H = 24
_ORDER = np.arange(-_H, _H + 1)
_PLOT_ORDERS = np.arange(1, 13)
_SAMPLES = 64
_TURNS = 4
_CONTACT_SAMPLES = 512


@dataclass(frozen=True)
class _Beam:
    ids: np.ndarray
    bearings: np.ndarray
    m: np.ndarray
    k: np.ndarray
    j: np.ndarray
    c: np.ndarray
    free: np.ndarray
    scale: np.ndarray
    probe: int                 # local node, not a DOF
    mass_kg: float
    first_rad_s: float

    @property
    def reference_stiffness(self):
        return self.mass_kg * self.first_rad_s**2 / len(self.bearings)

    def response(self, omega, order, force, *, with_reaction=False):
        """Single signed harmonic under a physical load in the x+i*y plane."""
        f = self.free
        w = omega * order
        m, k, j = (a[np.ix_(f, f)] for a in (self.m, self.k, self.j))
        d = k - w*w*m + w*omega*j + 1j*w*self.c
        q = linalg.solve(d, force[f], assume_a="sym")
        residual = _residual(self.scale[f], k@q, -w*w*(m@q), w*omega*(j@q),
                             1j*w*(self.c@q), -force[f])
        displacement = np.zeros(len(self.ids), complex)
        mask = f % 2 == 0
        displacement[f[mask]//2] = q[mask]
        if with_reaction:
            # Recover the constrained Y reaction magnitude for circular 1x whirl.
            # Damping acts only in the free coordinates in the baseline model.
            b = 2*self.bearings[0]
            reaction = (self.k[b, f] - w*w*self.m[b, f] + w*omega*self.j[b, f]) @ q - force[b]
            return displacement, residual, float(abs(reaction))
        return displacement, residual


@lru_cache(maxsize=5)
def _model(blob):
    # Key by the exact NPZ contents. Replacing a file under the same job
    # invalidates every modal/transfer cache, even on coarse file clocks.
    nodes, parts, fixed, supports, mass, stiffness = _read_shaft(BytesIO(blob))
    expected = (4*supports[:, None] + [0, 2]).ravel()
    if len(np.unique(supports)) != len(supports) or not np.array_equal(np.sort(expected), np.sort(fixed)):
        raise ValueError("支承位置与径向约束不一致。")
    dof_parts = np.repeat(parts, 4)
    for matrix in (mass, stiffness):
        if np.any(matrix[dof_parts[:, None] != dof_parts]):
            raise ValueError("故障预览暂不支持轴间耦合矩阵。")
    diametral, polar = _disk_inertia(BytesIO(blob), len(nodes))
    _, loads = _midspan_unbalance(nodes, parts, mass, np.setdiff1d(np.arange(len(mass)), fixed))
    beams = []
    for load in loads:
        ids = np.flatnonzero(parts == load["mesh_part"])
        ids = ids[np.argsort(nodes[ids, 2])]
        bearings = np.flatnonzero(np.isin(ids, supports))
        if len(bearings) < 2 or np.any(np.diff(nodes[ids, 2]) <= 0):
            raise ValueError("每根转轴需要不同位置的径向支承和有效跨度。")
        plane = (4*ids[:, None] + [0, 1]).ravel()
        for matrix in (mass, stiffness):
            if (not np.allclose(matrix[np.ix_(plane, plane)], matrix[np.ix_(plane+2, plane+2)],
                                rtol=1e-12, atol=0) or np.any(matrix[np.ix_(plane, plane+2)])):
                raise ValueError("故障预览要求原始轴系为横向各向同性梁。")
        m, k = (a[np.ix_(plane, plane)] for a in (mass, stiffness))
        j = _polar_block(m, diametral[ids], polar[ids])
        free = np.setdiff1d(np.arange(len(m)), 2*bearings)
        mf = m[np.ix_(free, free)]
        values, basis = linalg.eigh(k[np.ix_(free, free)], mf)
        if not np.all(values > 0):
            raise ValueError("轴系支承不足，无法计算稳态故障响应。")
        dual = mf @ basis
        c = (dual * (2*DAMPING_RATIO*np.sqrt(values))) @ dual.T
        scale = np.where(plane % 2 == 0, 1., 1./np.ptp(nodes[ids, 2]))
        probe = int(np.flatnonzero(ids == load["node"])[0])
        beams.append(_Beam(ids, bearings, m, k, j, c, free, scale, probe,
                           load["mass_kg"], math.sqrt(values[0])))
    return nodes, parts, supports, beams


@lru_cache(maxsize=12)
def _healthy(blob, omega):
    nodes, _, _, beams = _model(blob)
    z = np.zeros(len(nodes), complex)
    errors, reactions = [], []
    for beam in beams:
        force = np.zeros(len(beam.m))
        force[2*beam.probe] = beam.mass_kg * ECCENTRICITY_M * omega**2
        z[beam.ids], err, reaction = beam.response(omega, 1, force, with_reaction=True)
        errors.append(err)
        reactions.append(reaction)
    return z, max(errors), reactions


def _support(beam, omega, severity):
    """Release the first support only in Y. Solve the coupled real planes.

    The healthy bearing is an ideal constraint. A nonzero severity adds
    series compliance, not a percentage change to an infinite stiffness.
    """
    b = 2*beam.bearings[0]
    spring = beam.reference_stiffness / (4*severity)
    damper = 2 * DAMPING_RATIO * math.sqrt(spring * beam.mass_kg / len(beam.bearings))
    n = len(beam.m)
    x, y = beam.free, np.r_[beam.free, b]
    m, k = (linalg.block_diag(a[np.ix_(x, x)], a[np.ix_(y, y)]) for a in (beam.m, beam.k))
    c = linalg.block_diag(beam.c, beam.c, [[damper]])
    k[-1, -1] += spring
    g = np.zeros_like(m)
    g[:len(x), len(x):] = beam.j[np.ix_(x, y)]
    g[len(x):, :len(x)] = -g[:len(x), len(x):].T
    free = np.r_[x, y+n]
    f = np.zeros(2*n, complex)
    f[2*beam.probe] = beam.mass_kg*ECCENTRICITY_M*omega**2
    f[n+2*beam.probe] = -1j*f[2*beam.probe]
    d = k - omega**2*m + 1j*omega*(c + omega*g)
    # Symmetric diagonal scaling protects the near-rigid limit.
    scale = 1/np.sqrt(np.diag(k))
    q = scale * linalg.solve(scale[:, None]*d*scale, scale*f[free])
    err = _residual(np.r_[beam.scale[x], beam.scale[y]], k@q, -omega**2*(m@q),
                    1j*omega*(c@q), 1j*omega**2*(g@q), -f[free])
    out = np.zeros_like(f)
    out[free] = q
    u, v = out[:n:2], out[n::2]
    support_peak = float(abs(v[b//2]))
    reaction = math.hypot(spring, omega*damper) * support_peak
    return (u+1j*v)/2, (u-1j*v).conj()/2, err, spring, damper, support_peak*1e6, reaction


@lru_cache(maxsize=8)
def _receptance(blob, shaft, omega):
    beam = _model(blob)[3][shaft]
    unit = np.zeros(len(beam.m))
    unit[2*beam.probe] = 1.
    rows, errors = zip(*(beam.response(omega, h, unit) for h in _ORDER))
    return np.asarray(rows), max(errors)


def _reconstruct(z, count):
    """Complex Fourier series. The first axis contains signed orders."""
    grid = np.zeros((count, *z.shape[1:]), complex)
    grid[_ORDER] = z
    return np.fft.ifft(grid, axis=0, norm="forward")


def _contact(transfer, probe, healthy, severity):
    """One fixed high spot on the +X side, positive sliding along +Y.

    F_x = -p, F_y = -mu*p; p = k*max(x-gap,0). Balance the retained
    Fourier coefficients of pressure with a semi-smooth active-set Newton
    iteration. No contact force is applied where the clearance is open.
    """
    mu = .12
    radius = abs(healthy[probe])
    if not radius > 0:
        raise ValueError("测点没有可用于设定碰摩间隙的基线响应。")
    gap = radius*(1 - .9*severity)
    # A compliant local spot. The reference stiffness is the inverse
    # static point compliance, independent of speed or display gain.
    stiffness = .4 / float(transfer[_H, probe].real)
    t = (1 + 1j*mu)*transfer
    a = (t[:, probe] + t[::-1, probe].conj())/2
    n = _CONTACT_SAMPLES
    x0 = (healthy[probe]*np.exp(1j*math.tau*np.arange(n)/n)).real
    pressure = np.zeros(len(_ORDER), complex)
    for step in range(1, 21):
        delta = x0 - _reconstruct(a*pressure, n).real - gap
        actual = stiffness*np.maximum(delta, 0.)
        mismatch = pressure - np.fft.fft(actual, norm="forward")[_ORDER]
        residual = float(np.max(abs(mismatch)) / (stiffness*radius))
        if residual < 1e-9:
            break
        mask = np.fft.fft(delta > 0, norm="forward")
        jac = np.eye(len(a)) + stiffness*mask[_ORDER[:, None] - _ORDER]*a
        pressure -= linalg.solve(jac, mismatch)
    else:
        raise ValueError("该转速下碰摩周期解未收敛，请更换转速。")
    z = -t * pressure[:, None]
    z[_H+1] += healthy
    return z, {"gap_um": gap*1e6, "contact_stiffness_n_m": stiffness, "friction": mu,
               "contact_peak_n": float(np.max(actual)), "contact_fraction": float(np.mean(delta>0))}, {
                   "contact_iterations": step, "contact_relative_residual": residual,
                   "contact_collocation_points": n, "contact_harmonics": _H}


def _sensor(z):
    v = _reconstruct(z, _SAMPLES) * 1e6
    orders = np.hypot(abs(z[_H+_PLOT_ORDERS]), abs(z[_H-_PLOT_ORDERS]))
    return {"x_um": np.tile(v.real, _TURNS).tolist(), "y_um": np.tile(v.imag, _TURNS).tolist(),
            "orders_um": (orders*1e6).tolist(), "rms_um": float(np.linalg.norm(z)*1e6),
            "peak_um": float(np.max(abs(v))), "dc_um": float(abs(z[_H])*1e6)}


def _number(value, low, high, label):
    if (type(value) not in (int, float) or not low <= value <= high
            or not math.isfinite(value)):
        raise ValueError(f"{label}必须是 {low:g} 至 {high:g} 的有限数值。")
    return float(value)


def solve_fault(matrix_path, spec, *, machine_family=None, fault="unbalance",
                severity=.5, shaft=0, rpm=None):
    """JSON-ready steady orbit and comparison for one selected shaft.

    Severity is a dimensionless scenario control in [0,1], not a measured
    defect size. Reset by requesting 'healthy' or severity zero.
    """
    if not isinstance(fault, str) or fault not in LABELS:
        raise ValueError("无法识别故障类型。")
    severity = _number(severity, 0, 1, "故障程度")
    if fault == "healthy" or severity < 1.e-12:
        severity = 0.
    ceiling, basis = preview_speed_range(fan_geometry(spec)[0], machine_family=machine_family)
    rpm = _number(ceiling if rpm is None else rpm, 1, ceiling, "转速 rpm")
    omega = rpm * RAD_PER_SECOND_PER_RPM
    path = Path(matrix_path)
    if path.stat().st_size > 16*1024**2:
        raise ValueError("轴系有限元文件超过预览容量。")
    blob = path.read_bytes()
    try:
        nodes, parts, supports, beams = _model(blob)
    except (BadZipFile, KeyError, IndexError, OSError, linalg.LinAlgError) as exc:
        raise ValueError("故障模拟需要已完成的轴系梁有限元模型。") from exc
    if type(shaft) is not int or not 0 <= shaft < len(beams):
        raise ValueError("所选轴不在该模型内。")
    beam = beams[shaft]
    mid = int(beam.ids[beam.probe])
    healthy, healthy_err, reactions = _healthy(blob, omega)
    support_peak, reaction = 0., reactions[shaft]
    z = np.zeros((len(_ORDER), len(nodes)), complex)
    z[_H+1] = healthy
    error = healthy_err
    u = beam.mass_kg*ECCENTRICITY_M
    params = {"baseline_eccentricity_um": ECCENTRICITY_M*1e6,
              "baseline_unbalance_kg_m": u, "mass_kg": beam.mass_kg,
              "first_natural_hz": beam.first_rad_s/math.tau,
              "damping_ratio": DAMPING_RATIO, "load_node": mid,
              "baseline_force_n": u*omega**2}
    quality = {"engineering_verified": False}
    description = "保留 1 μm 残余偏心，未附加故障。"
    notes = []
    if severity > 0 and fault == "unbalance":
        # Re-evaluate the FE load at exactly the same station and phase.
        e = ECCENTRICITY_M * (1 + 15*severity)
        force = np.zeros(len(beam.m))
        force[2*beam.probe] = beam.mass_kg*e*omega**2
        z[_H+1, beam.ids], error = beam.response(omega, 1, force)
        params.update(eccentricity_um=e*1e6, unbalance_kg_m=beam.mass_kg*e,
                      force_n=float(force[2*beam.probe]))
        description = f"等效偏心 {e*1e6:.3g} μm，同步离心力 {params['force_n']:.4g} N。"
    elif severity > 0 and fault == "misalignment":
        # A stationary coupling reaction in X, split between the two
        # whirl directions. Real force = k*offset*cos(2*omega*t).
        at = int(beam.free[beam.free%2 == 0][0])
        offset = severity*50e-6
        coupling = .5*beam.reference_stiffness
        amplitude = offset*coupling
        force = np.zeros(len(beam.m))
        force[at] = amplitude/2
        for h in (-2, 2):
            z[_H+h, beam.ids], err = beam.response(omega, h, force)
            error = max(error, err)
        params.update(load_node=int(beam.ids[at//2]), offset_um=offset*1e6,
                      coupling_stiffness_n_m=coupling, force_2x_n=amplitude)
        description = f"等效偏移 {offset*1e6:.3g} μm，轴端 2× 横向力峰值 {amplitude:.4g} N。"
        notes.append("不对中仅以首个横向自由节点的二倍频载荷模拟，未求解实际联轴器、轴向或扭转运动。")
    elif severity > 0 and fault == "support":
        forward, backward, error, spring, damping, support_peak, reaction = _support(beam, omega, severity)
        z[_H+1, beam.ids], z[_H-1, beam.ids] = forward, backward
        params.update(support_node=int(beam.ids[beam.bearings[0]]), support_stiffness_n_m=spring,
                      support_damping_ns_m=damping)
        description = f"首支承 Y 向刚度 {spring:.4g} N/m，支承位移峰值 0 → {support_peak:.4g} μm。"
        notes.append("首支承 Y 向简支改为弹簧与黏性阻尼，程度越大柔度越高。X 向仍为简支。")
    elif severity > 0 and fault == "rub":
        transfer, error = _receptance(blob, shaft, omega)
        z[:, beam.ids], contact, audit = _contact(transfer, beam.probe, healthy[beam.ids], severity)
        params.update(contact)
        quality.update(audit)
        description = (f"局部间隙 {contact['gap_um']:.4g} μm，接触峰值 {contact['contact_peak_n']:.4g} N，"
                       f"每转接触 {100*contact['contact_fraction']:.1f}%。")
        notes.append("局部碰摩假设 +X 侧存在高点，间隙相对本转速健康轨道半径设定。单边弹簧和定向滑动摩擦采用 24 阶周期近似，不含次谐波或非周期运动。")
    quality["max_balance_residual"] = max(healthy_err, error)
    if (not np.isfinite(z).all() or not math.isfinite(quality["max_balance_residual"])
            or quality["max_balance_residual"] > 1e-6):
        raise ValueError("故障响应未通过全自由度力平衡检查。")
    baseline = np.zeros(len(_ORDER), complex)
    baseline[_H+1] = healthy[mid]
    before, after = _sensor(baseline), _sensor(z[:, mid])
    for case, coefficients in ((before, baseline), (after, z[:, mid])):
        case["velocity_rms_mm_s"] = float(np.linalg.norm(omega*_ORDER*coefficients)*1e3)

    if fault == "support":
        before.update(support_peak_um=0., support_force_peak_n=reactions[shaft])
        after.update(support_peak_um=support_peak, support_force_peak_n=reaction)
        params.update(support_displacement_delta_um=support_peak, support_force_delta_n=reaction-reactions[shaft])
    # One periodic orbit suffices for all animation frames. Avoid sending
    # three duplicates of every node while retaining four plotted cycles.
    field = _reconstruct(z, _SAMPLES) * 1e6
    phase = math.tau*np.arange(_TURNS*_SAMPLES)/_SAMPLES
    times = (phase/omega).tolist()
    return {"status": "complete", "model_type": "shaft-beam", "fault": fault, "label": LABELS[fault],
            "shaft": shaft, "shaft_count": len(beams), "severity": severity, "rpm": rpm,
            "max_rpm": ceiling, "probe_node": mid, "station_m": float(nodes[mid, 2]),
            "time_s": times, "orders": _PLOT_ORDERS.tolist(), "frequency_hz": (_PLOT_ORDERS*rpm/60).tolist(),
            "healthy": before, "injected": after, "parameters": params, "description": description,
            "quality": quality, "source_model_sha256": sha256(blob).hexdigest(),
            "method": "稳速有限元谐波平衡", "equation": "M q̈ + (C + Ω G) q̇ + K q = F + F_fault",
            "assumptions": notes + [
                "每轴独立同速，按模型质量、刚度、轴盘陀螺矩阵与静止模态 2% 阻尼求稳态周期响应。健康轴保留简支和中部 1 μm 偏心。",
                "各阶为径向位移均方根，合并正反进动。总位移均方根含中心偏移，速度由谐波导数计算。每转采样 64 点，重复 4 圈。",
                f"转速范围依据为{basis}。故障参数为概念假设，仅供对照，不能用于诊断或确定安全转速。"],
            "animation": {"nodes_m": nodes.tolist(), "stations_m": nodes[:, 2].tolist(),
                          "mesh_parts": parts.tolist(), "node_ids": np.arange(len(nodes)).tolist(),
                          "time_s": times[:_SAMPLES], "phase_rad": phase[:_SAMPLES].tolist(), "support_nodes": supports.tolist(),
                          "sample_rate_hz": rpm/60*_SAMPLES, "max_deflection_um": float(np.max(abs(field))),
                          "x_um": field.real.tolist(), "y_um": field.imag.tolist()}}
