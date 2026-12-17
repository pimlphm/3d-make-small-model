"""Implicit trapezoidal integration for isotropic, independent Studio shafts.

Writing z=x+i y in the +Z fixed frame gives
M z'' + (C - i Ω(t) J) z' + K z = U (Ω² - i Ω') exp(i φ).
The entire free system is retained. J includes shaft and attached spin inertia.
"""
import math

import numpy as np
from scipy import linalg, signal

from .rotor_studies import _disk_inertia, _polar_block, _residual, _synchronous_roots
from .sketch_runup import DAMPING_RATIO


def _integrate(m, k, c, j, force, omega, excitation, dt, stride, scale, probe, audit):
    # r = h/2. With a single congruence transform Bᵀ(M+rC+r²K)B=I,
    # BᵀJB=diag(g), the speed-varying left side becomes diagonal.
    # Store p=(I-i r Ω diag(g))v, then p' = 2 BᵀM Bv - 2r BᵀK Bq - p + r ΣF.
    r = dt/2
    g, b = linalg.eigh(j, m+r*c+r*r*k)
    n = len(m)
    operator = np.ascontiguousarray(np.hstack((2*b.T@m@b, -2*r*b.T@k@b)), dtype=complex)
    state = np.zeros(2*n, complex)
    v, q = state[:n], state[n:]
    p = np.zeros(n, complex)
    rhs = r*(b.T@force)
    spin = 1j*r*g
    history = np.zeros(((len(omega)-1)//stride+1, 2*n), complex)
    check = np.unique(np.linspace(1, len(omega)-1, 129, dtype=int))
    snapshots = np.empty((len(check) if audit else 0, 2, 2*n), complex)
    monitor = 0
    target = check[0] if audit else -1
    # Precompute the known factors in small contiguous tiles. Only the
    # state recurrence remains sequential. Preserve the complex128 order
    # of the two-grid reference method and every original sample point.
    # Process short contiguous row panels as a batched GEMV. For the small
    # beam matrices even a single BLAS thread-team launch per time step
    # can cost much more than all arithmetic. Bound work per panel without
    # changing the summation order within a row or global thread settings.
    rows = min(n, 16 if n <= 96 else 8 if n <= 192 else 4)
    panels = np.pad(operator, ((0, (-n) % rows), (0, 0))).reshape(-1, rows, 2*n)
    products = np.empty(panels.shape[:2], complex)
    product = products.ravel()[:n]
    velocity = np.empty_like(p)
    increment = np.empty_like(p)
    for start in range(1, len(omega), 256):
        stop = min(start+256, len(omega))
        impulses = (excitation[start-1:stop-1]+excitation[start:stop])[:, None]*rhs
        divisors = 1 - spin*omega[start:stop, None]
        for i, (impulse, divisor) in enumerate(zip(impulses, divisors), start):
            if i == target:
                snapshots[monitor, 0] = state
            np.matmul(panels, state, out=products)
            np.subtract(product, p, out=p)
            p += impulse
            np.divide(p, divisor, out=velocity)
            np.add(v, velocity, out=increment)
            increment *= r
            q += increment
            v[:] = velocity
            if i % stride == 0:
                history[i//stride] = state
            if i == target:
                snapshots[monitor, 1] = state
                monitor += 1
                target = check[monitor] if monitor < len(check) else -1

    observed = history[:, n:] @ b[probe].T
    if not audit:
        return observed
    # Reconstruct before/after physical states to audit the discretized
    # momentum equation on every free DOF, including spin at both ends.
    old, new = np.transpose(np.asarray(snapshots), (1, 0, 2))
    v0, v1 = old[:, :n]@b.T, new[:, :n]@b.T
    avg_q = ((old[:, n:]+new[:, n:])*.5) @ b.T
    spin_v = .5*(omega[check-1, None]*v0 + omega[check, None]*v1)
    load = .5*(excitation[check-1]+excitation[check])[:, None]*force
    error = _residual(scale, ((v1-v0)/dt)@m, (.5*(v1+v0))@c, -1j*spin_v@j, avg_q@k, -load)
    return observed, history[:, :n]@b[probe].T, history[:, n:], b, error


def integrate_gyroscopic(path, nodes, parts, mass, stiffness, free, probes, loads,
                         rate, stride, lowpass, schedule, ceiling, duration):
    diametral, polar = _disk_inertia(path, len(nodes))
    length = round(duration*rate)+1
    high_q = np.zeros((length, len(probes)), complex)
    high_v = np.zeros_like(high_q)
    coarse_q = np.zeros(((length+1)//2, len(probes)), complex)
    animation = np.zeros(((length-1)//stride+1, len(mass)))
    residuals, rates = [], []
    dof_parts = np.repeat(parts, 4)
    for matrix in (mass, stiffness):
        if np.any(matrix[dof_parts[:, None] != dof_parts]):
            raise ValueError("当前时程算法不支持轴间耦合。")
    for load in loads:
        ids = np.flatnonzero(parts == load["mesh_part"])
        plane = (4*ids[:, None]+[0, 1]).ravel()
        local = np.flatnonzero(np.isin(plane, free))
        dofs = plane[local]
        if not np.array_equal(np.isin(plane+2, free), np.isin(plane, free)):
            raise ValueError("两平面支承不一致。")
        for matrix in (mass, stiffness):
            if (not np.allclose(matrix[np.ix_(plane, plane)], matrix[np.ix_(plane+2, plane+2)], atol=0, rtol=1e-12)
                    or np.any(matrix[np.ix_(plane, plane+2)])):
                raise ValueError("当前时程算法要求各向同性轴系。")
        full_j = _polar_block(mass[np.ix_(plane, plane)], diametral[ids], polar[ids])
        j = full_j[np.ix_(local, local)]
        m, k = (a[np.ix_(dofs, dofs)] for a in (mass, stiffness))
        values, basis = linalg.eigh(k, m)
        if np.min(values) <= 0:
            raise ValueError("时程需要完整的径向支承。")
        dual = m@basis
        c = (dual*(2*DAMPING_RATIO*np.sqrt(values)))@dual.T
        selected = np.flatnonzero([probe["mesh_part"] == load["mesh_part"] for probe in probes])
        observe = np.searchsorted(dofs, [4*probes[i]["node"] for i in selected])
        force = np.zeros(len(m))
        force[observe[0]] = load["unbalance_kg_m"]
        scale = np.where(dofs % 2 == 0, 1., 1./np.ptp(nodes[ids, 2]))
        # Resolve nearby synchronous resonances more finely without changing
        # the exported common sample grid, then compare both integration grids.
        poles = [rpm for sign, rpm in _synchronous_roots(m, k, j, 1.3*ceiling) if sign == 1]
        factor = max(1, math.ceil(144*min(ceiling, max(poles, default=0.))/(60*rate)))
        rates.append(rate*factor)
        time = np.arange((length-1)*factor+1) / rates[-1]
        _, _, omega, alpha, phase = schedule(time, ceiling)
        excitation = (omega**2-1j*alpha)*np.exp(1j*phase)
        coarse_q[:, selected] = _integrate(m,k,c,j,force,omega[::2],excitation[::2],
                                           2/rates[-1],factor,scale,observe,False)
        q,v,h,b,error = _integrate(m,k,c,j,force,omega,excitation,1/rates[-1],factor,scale,observe,True)
        residuals.append(error)
        high_q[:, selected] = q
        high_v[:, selected] = v
        filtered = signal.resample_poly(h, 1, stride, window=lowpass, axis=0) @ b.T
        animation[:, dofs] = filtered.real
        animation[:, dofs+2] = filtered.imag
    return (*[np.hstack((a.real,a.imag)) for a in (high_q, high_v, coarse_q)],
            animation, max(residuals), rates)
