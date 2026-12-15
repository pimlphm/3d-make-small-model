"""Linear, fixed-frame studies of the independent isotropic Studio rotor beams.

All calculations retain every free FE coordinate. Circular decomposition is
exact for equal, uncoupled x/y planes. Other models must use a general solver.
"""

import csv
from functools import lru_cache
import hashlib
import io
from itertools import permutations
import math
from pathlib import Path

import numpy as np
from scipy import linalg

from .sketch_runup import (DAMPING_RATIO, ECCENTRICITY_M, RAD_PER_SECOND_PER_RPM,
                           _midspan_unbalance, _read_shaft, fan_geometry, preview_speed_range)


GRAVITY = 9.80665
TOLERANCE = 1e-6
WHIRL = {1: "forward", -1: "backward"}


def _disk_inertia(path, count):
    with np.load(path, allow_pickle=False) as model:
        keys = ("disk_diametral_kg_m2", "disk_polar_kg_m2")
        if not any(key in model for key in keys):
            # Earlier Studio archives contain only circular shaft elements.
            return np.zeros(count), np.zeros(count)
        if not all(key in model for key in keys):
            raise ValueError("盘的径向与极转动惯量须一并提供。")
        inertia = tuple(model[key] for key in keys)
    for value in inertia:
        if (value.shape != (count,) or value.dtype.kind not in "fiu" or
                not np.all(np.isfinite(value) & (value >= 0))):
            raise ValueError("盘的节点惯量或单位无效。")
    return inertia


def _polar_block(mass, diametral, polar):
    # For circular sections Jp_shaft = 2 Jd_shaft. Recover only the distributed
    # shaft term, then add each disk's actual spin inertia (no axial offset).
    rotary = mass[1::2, 1::2] - np.diag(diametral)
    if np.any(np.diag(rotary) <= 0):
        raise ValueError("质量矩阵中的分布轴转动惯量无效。")
    result = np.zeros_like(mass)
    result[1::2, 1::2] = 2*rotary + np.diag(polar)
    return result


def _residual(scale, *terms):
    # Divide moments by shaft span before combining with forces.
    error = np.linalg.norm(scale * sum(terms), axis=-1)
    size = sum(np.linalg.norm(scale * term, axis=-1) for term in terms)
    return float(np.max(np.divide(error, size, out=np.zeros_like(error), where=size > 0)))


def _gravity(mass, stiffness, free, supports, nodes, stations, scale):
    # Solve in the downward-positive direction. Consistent loads include
    # supported nodes, so reactions must use the original uncondensed K and M.
    force = GRAVITY * mass[:, ::2].sum(axis=1)
    sag = np.zeros_like(force)
    sag[free] = linalg.solve(stiffness[np.ix_(free, free)], force[free], assume_a="pos")
    internal = stiffness @ sag
    reactions = (force-internal)[2*supports]
    weight = force[::2].sum()
    arms = stations - stations.min()
    moment = arms @ force[::2] + force[1::2].sum()
    residual = max(_residual(scale, internal[free], -force[free]),
                   float(abs(weight - reactions.sum())/weight),
                   float(abs(moment - arms[supports] @ reactions)/(weight * arms.max())))
    return {"node_ids": nodes.tolist(), "stations_m": stations.tolist(),
            "sag_um": (sag[::2]*1e6).tolist(), "max_sag_um": float(abs(sag[::2]).max()*1e6),
            "reactions_n": reactions.tolist(), "weight_n": float(weight), "residual": residual}


def _support_study(mass, stiffness, supports, first_omega, mass_kg, nodes, stations):
    # Replace the full set of radial constraints by isotropic ground springs.
    # The scaling is a sweep reference, not a fitted bearing coefficient.
    reference = mass_kg * first_omega**2 / len(supports)
    samples = reference * np.logspace(-2, 2, 17)

    def frequency(ids, value):
        sk = stiffness.copy()
        sk[2*ids, 2*ids] += value
        last = len(sk)-1
        reciprocal = linalg.eigh(mass, sk, subset_by_index=(last, last), eigvals_only=True)[0]
        return float(1 / (math.tau * math.sqrt(reciprocal)))

    hz = [frequency(supports, value) for value in samples]
    if min(np.diff(hz)) < -1e-6*max(hz) or hz[-1] > first_omega/math.tau * (1 + 1e-6):
        raise ValueError("弹性支承基频未通过刚度单调性或简支极限检查。")
    adjacent = []
    for i, at in enumerate(supports):
        for to in (at-1, at+1):
            if 0 <= to < len(nodes) and to not in supports:
                shifted = supports.copy()
                shifted[i] = to
                adjacent.append({"from_node": int(nodes[at]), "to_node": int(nodes[to]),
                                 "delta_m": float(stations[to] - stations[at]),
                                 "first_hz": frequency(shifted, reference)})
    return {"stiffness_n_m": samples.tolist(), "first_hz": hz, "rigid_hz": float(first_omega/math.tau),
            "reference_n_m": float(reference), "support_stations_m": stations[supports].tolist(),
            "adjacent_at_reference": adjacent}


def _synchronous_roots(mass, stiffness, polar, ceiling):
    """At ω = Ω, (M − sJ) q = Ω⁻² K q. K is SPD even if M − sJ is indefinite."""
    for sign in WHIRL:
        values = linalg.eigvalsh(mass - sign*polar, stiffness)
        for reciprocal in values[::-1]:
            if reciprocal <= 0:
                break
            speed = float(1 / math.sqrt(reciprocal) / RAD_PER_SECOND_PER_RPM)
            if speed > ceiling * (1 + 1e-12):
                break
            yield sign, min(speed, float(ceiling))


def _campbell(mass, stiffness, polar, free, scale, ceiling):
    """Solve the full undamped gyroscopic QEP by a real symmetric linearization.

    G = [[0,J],[-J,0]] in the two ordered (displacement, slope) planes.
    For exp(iωt), y = −is x gives (K + s Ωω J − ω² M)x = 0. Factoring
    K = LLᵀ, M = RRᵀ, the symmetric inverse pencil below acts on
    [Lᵀ x, ωRᵀ x]. Its eigenvalues are 1/ω in the positive circular basis.
    Negative roots are conjugated to get positive-frequency backward modes.
    """
    n = len(mass)
    count = min(n, 3)
    window = min(n, count + 5)
    # At most 8P3 = 336 assignments. Enumerating them avoids a dependency
    # on the optimization package in the offline preview worker.
    assignments = np.array(list(permutations(range(window), count)))
    inv_l = linalg.solve_triangular(linalg.cholesky(stiffness, lower=True), np.eye(n), lower=True)
    pencil = np.zeros((2*n, 2*n))
    pencil[:n, n:] = inv_l @ linalg.cholesky(mass, lower=True)
    pencil[n:, :n] = pencil[:n, n:].T
    spin = inv_l @ polar @ inv_l.T
    roots = list(_synchronous_roots(mass, stiffness, polar, ceiling))
    pending = np.unique(np.r_[np.linspace(0, ceiling, 41), [v for _, v in roots]])[::-1].tolist()
    rpm = []
    branches = {(s, i): {"mode": i+1, "whirl": label, "hz": [], "min_mac": 1.0,
                         "rotation_index": s, "orbit_axis_ratio": 1.0, "veering_rpm": []}
                for s, label in WHIRL.items() for i in range(count)}
    previous = {}
    crossings = []
    max_error = 0.0
    refinements = 0
    while pending:
        speed = pending.pop()
        omega = speed*RAD_PER_SECOND_PER_RPM
        pencil[:n, :n] = -omega*spin
        trial = {}
        for sign in WHIRL:
            subset = (2*n-window, 2*n-1) if sign > 0 else (0, window-1)
            values, vectors = linalg.eigh(pencil, subset_by_index=subset)
            order = np.arange(window-1, -1, -1) if sign > 0 else np.arange(window)
            frequencies = sign / values[order]
            shapes = inv_l.T @ vectors[:n, order]
            shapes /= np.sqrt(np.sum(shapes*(mass @ shapes), axis=0))
            # Within each exact circular subspace complex mass-MAC equals
            # single-plane mass-MAC. Reassign one-to-one even through crossings.
            if sign in previous:
                mac = np.abs(previous[sign].T @ mass @ shapes)**2
                scores = mac[np.arange(count), assignments].sum(axis=1)
                ix = assignments[np.argmax(scores)]
                quality = mac[np.arange(count), ix]
            else:
                ix = np.arange(count)
                quality = np.ones(count)
            trial[sign] = shapes[:, ix], frequencies, ix, quality
        # A massive overhung disk can turn the mode shapes sharply in a
        # single nominal step. Refine both senses before committing a match.
        if (rpm and min(np.min(item[3]) for item in trial.values()) < .95
                and speed-rpm[-1] > ceiling/40960 and refinements < 80):
            pending.extend([speed, (rpm[-1]+speed)/2])
            refinements += 1
            continue
        rpm.append(speed)
        for sign, (q, frequencies, ix, quality) in trial.items():
            previous[sign] = q
            w = frequencies[ix]
            if np.any(w <= 0):
                raise ValueError("Campbell 分支频率无效。")
            # Both planes have identical absolute force errors. All free
            # coordinates are included, without a truncated modal projection.
            error = _residual(scale, q.T @ stiffness, (sign*omega*w[:, None])*(q.T @ polar),
                              -w[:, None]**2*(q.T @ mass))
            max_error = max(error, max_error)
            if omega:
                x = q[free % 2 == 0]
                y = -1j*sign*x
                forward = np.sum(np.abs((x+1j*y)/2)**2, axis=0)
                backward = np.sum(np.abs((x-1j*y)/2)**2, axis=0)
                if np.any(sign*(forward-backward) <= 0):
                    raise ValueError("进动方向无法由侧向振型确定。")
            for i, frequency in enumerate(w):
                branch = branches[sign, i]
                hz = float(frequency / math.tau)
                branch["hz"].append(hz)
                branch["min_mac"] = min(branch["min_mac"], float(quality[i]))
                gap = np.min(abs(np.delete(frequencies, ix[i])-frequency))/frequency
                if omega and (gap < .01 or quality[i] < .9):
                    branch["veering_rpm"].append(float(speed))
                if (any(s == sign and speed == root for s, root in roots)
                        and abs(frequency - omega) <= 1e-7*omega):
                    crossings.append({"mode": i+1, "whirl": WHIRL[sign], "rpm": float(speed), "hz": hz})
    return {"rpm": rpm, "branches": list(branches.values()), "crossings": crossings,
            "tracking_refinements": refinements,
            "zero_speed": "zero_speed_unclassified", "max_qep_residual": max_error}, roots


def _unbalance(mass, stiffness, polar, free, scale, force, node, probe, ceiling, roots):
    """Full synchronous forward harmonic response under UΩ² at the selected node."""
    values, basis = linalg.eigh(stiffness, mass)
    if np.min(values) <= 0:
        raise ValueError("支承轴系刚度非正定。")
    natural = np.sqrt(values)
    dual = mass @ basis
    damping = (dual * (2*DAMPING_RATIO*natural)) @ dual.T
    centers = np.array([rpm for sign, rpm in roots if sign > 0])
    neighborhoods = centers[:, None] * (1 + DAMPING_RATIO*np.linspace(-4, 4, 41))
    speeds = np.r_[np.linspace(0, ceiling, 161), neighborhoods.ravel()]
    rpm = np.unique(speeds[(speeds >= 0) & (speeds <= ceiling)])
    omega = rpm * RAD_PER_SECOND_PER_RPM
    q = np.zeros((len(rpm), len(free)), dtype=complex)
    for i, w in enumerate(omega[1:], 1):
        dynamic = stiffness - w*w*(mass-polar) + 1j*w*damping
        q[i] = linalg.solve(dynamic, w*w*force, assume_a="sym")
    speed = omega[:, None]
    residual = _residual(scale, q @ stiffness, -speed**2*(q @ mass), speed**2*(q @ polar),
                         1j*speed*(q @ damping), -speed**2*force)
    orbit = q[:, probe]
    amplitude = np.abs(orbit)*1e6
    peak = int(amplitude.argmax())
    return {"rpm": rpm.tolist(), "amplitude_um": amplitude.tolist(),
            "phase_deg": [None] + (-np.angle(orbit[1:], deg=True)).tolist(),
            "peak_um": float(amplitude[peak]), "peak_rpm": float(rpm[peak]), "node": node,
            "residual": residual, "unbalance_kg_m": float(force[probe])}


def _study(nodes, supports, stations, mass, stiffness, diametral, polar, load, ceiling):
    ids = (4*nodes[:, None] + np.arange(2)).ravel()
    for matrix in (mass, stiffness):
        if (not np.allclose(matrix[np.ix_(ids, ids)], matrix[np.ix_(ids+2, ids+2)], rtol=1e-12, atol=0)
                or np.any(matrix[np.ix_(ids, ids+2)])):
            raise ValueError("当前进动分解仅适用于各向同性、两平面解耦的轴系。")
    m, k = (matrix[np.ix_(ids, ids)] for matrix in (mass, stiffness))
    p = _polar_block(m, diametral[nodes], polar[nodes])
    free = np.setdiff1d(np.arange(len(m)), 2*supports)
    scale = np.where(free % 2 == 0, 1., 1/np.ptp(stations))
    mf, kf, pf = (matrix[np.ix_(free, free)] for matrix in (m, k, p))
    gravity = _gravity(m, k, free, supports, nodes, stations, scale)
    campbell, roots = _campbell(mf, kf, pf, free, scale, ceiling)
    first_omega = campbell["branches"][0]["hz"][0] * math.tau
    support = _support_study(m, k, supports, first_omega, load["mass_kg"], nodes, stations)
    probe = np.flatnonzero(ids[free] == 4*load["node"])[0]
    force = np.zeros(len(free))
    force[probe] = load["unbalance_kg_m"]
    unbalance = _unbalance(mf, kf, pf, free, scale, force, load["node"], probe, ceiling, roots)
    residuals = [gravity["residual"], unbalance["residual"], campbell["max_qep_residual"]]
    if not np.all(np.isfinite(residuals)) or max(residuals) > TOLERANCE:
        raise ValueError("转子仿真未通过静力平衡、动力平衡或进动模态残差检查。")
    return {"mesh_part": load["mesh_part"], "mass_kg": load["mass_kg"],
            "support_nodes": nodes[supports].tolist(), "polar_kg_m2": float(p.sum()),
            "disk_polar_kg_m2": float(polar[nodes].sum()), "campbell": campbell,
            "gravity": gravity, "support": support, "unbalance": unbalance}


@lru_cache(maxsize=4)
def _solve(path, digest, ceiling, speed_basis, machine_family):
    nodes, parts, fixed, supports, mass, stiffness = _read_shaft(path)
    expected = (4*supports[:, None] + [0, 2]).ravel()
    if len(np.unique(supports)) != len(supports) or not np.array_equal(np.sort(expected), np.sort(fixed)):
        raise ValueError("轴系支承节点与径向约束不一致。")
    dof_parts = np.repeat(parts, 4)
    for matrix in (mass, stiffness):
        if np.any(matrix[dof_parts[:, None] != dof_parts]):
            raise ValueError("独立轴系求解不适用于轴间耦合矩阵。")
    diametral, polar = _disk_inertia(path, len(nodes))
    free = np.setdiff1d(np.arange(len(mass)), fixed)
    _, loads = _midspan_unbalance(nodes, parts, mass, free)
    shafts = []
    for load in loads:
        ids = np.flatnonzero(parts == load["mesh_part"])
        ids = ids[np.argsort(nodes[ids, 2])]
        stations = nodes[ids, 2]
        local_supports = np.flatnonzero(np.isin(ids, supports))
        if len(local_supports) < 2 or np.any(np.diff(stations) <= 0):
            raise ValueError("轴系需有两个以上不同位置的径向支承及有效轴向跨度。")
        shafts.append(_study(ids, local_supports, stations, mass, stiffness, diametral, polar, load, ceiling))
    peak = max((s["unbalance"] for s in shafts), key=lambda u: u["peak_um"])
    critical = [c["rpm"] for s in shafts for c in s["campbell"]["crossings"] if c["whirl"] == "forward"]
    summary = {"max_rpm": ceiling, "first_critical_rpm": min(critical, default=None),
               "peak_um": peak["peak_um"], "peak_rpm": peak["peak_rpm"],
               "max_sag_um": max(s["gravity"]["max_sag_um"] for s in shafts),
               "max_balance_residual": max(s[key]["residual"] for s in shafts for key in ("gravity", "unbalance")),
               "max_qep_residual": max(s["campbell"]["max_qep_residual"] for s in shafts),
               "machine_family": machine_family, "speed_range_basis": speed_basis, "engineering_verified": False,
               "eccentricity_m": ECCENTRICITY_M, "damping_ratio": DAMPING_RATIO, "gravity_m_s2": GRAVITY}
    return {"status": "complete", "model_type": "shaft-beam", "source_model_sha256": digest,
            "summary": summary, "shafts": shafts, "equation": "M q̈ + (C + Ω G) q̇ + K q = f",
            "assumptions": [
                "各轴独立、正向同速，固定坐标系 +Z 轴，沿用当前模型的径向简支及 M、K。轴截面极惯量取径向惯量的两倍，另计模型中盘的极惯量。",
                "Campbell 图跟踪静止前 3 对无阻尼弯曲模态，零速不分进动方向。标注频率与 1× 相交处，反进动交点不计入正向同步临界转速。",
                "稳态不平衡响应含陀螺项，采用静止各阶 2% 阻尼。每轴近中点施加 1 μm 等效偏心并在同点取单峰幅值与滞后角。峰值取自离散采样。",
                "重力静挠度按水平轴计算，向下为正，反力向上为正。刚度扫描单独将各简支替换为相同的各向同性地基弹簧，参考刚度为总质量乘简支基频角频率平方再除以支承数。",
                f"转速范围依据为{speed_basis}。支承刚度、材料、不平衡量及转速为概念工况，结果不能作为实际设备运行限值。"]}


def solve_rotor_studies(path, spec, *, machine_family=None):
    """Return JSON-ready studies for a Studio dynamic-model.npz."""
    path = Path(path)
    fan_radius, _ = fan_geometry(spec)
    ceiling, speed_basis = preview_speed_range(fan_radius, machine_family=machine_family)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    result = _solve(path, digest, ceiling, speed_basis, machine_family)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            _solve.cache_clear()
            raise ValueError("轴系模型在计算期间发生变化，请重新求解。")
    return result


def rotor_studies_csv(result):
    """Return a single long-format CSV string (without encoding or BOM)."""
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=[
        "mesh_part", "study", "mode", "whirl", "node", "station_m", "rpm", "frequency_hz",
        "amplitude_um", "phase_lag_deg", "sag_um", "reaction_n", "stiffness_n_m", "shift_to_node"])
    writer.writeheader()
    for shaft in result["shafts"]:
        def row(study, **values):
            writer.writerow({"mesh_part": shaft["mesh_part"], "study": study, **values})

        campbell, unbalance = shaft["campbell"], shaft["unbalance"]
        gravity, support = shaft["gravity"], shaft["support"]
        for branch in campbell["branches"]:
            for rpm, hz in zip(campbell["rpm"], branch["hz"]):
                if rpm == 0 and branch["whirl"] == "backward":
                    continue
                row("campbell", mode=branch["mode"], whirl=branch["whirl"] if rpm else campbell["zero_speed"],
                    rpm=rpm, frequency_hz=hz)
        for crossing in campbell["crossings"]:
            row("crossing_1x", mode=crossing["mode"], whirl=crossing["whirl"],
                rpm=crossing["rpm"], frequency_hz=crossing["hz"])
        for rpm, amplitude, lag in zip(unbalance["rpm"], unbalance["amplitude_um"], unbalance["phase_deg"]):
            row("unbalance_1x", node=unbalance["node"], rpm=rpm, amplitude_um=amplitude, phase_lag_deg=lag)
        reactions = dict(zip(shaft["support_nodes"], gravity["reactions_n"]))
        for node, z, sag in zip(gravity["node_ids"], gravity["stations_m"], gravity["sag_um"]):
            row("gravity", node=node, station_m=z, sag_um=sag, reaction_n=reactions.get(node))
        for k, hz in zip(support["stiffness_n_m"], support["first_hz"]):
            row("support", stiffness_n_m=k, frequency_hz=hz)
        for shift in support["adjacent_at_reference"]:
            row("adjacent_support", stiffness_n_m=support["reference_n_m"], frequency_hz=shift["first_hz"],
                node=shift["from_node"], shift_to_node=shift["to_node"])
    return stream.getvalue()
