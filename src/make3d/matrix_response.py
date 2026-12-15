"""Linear rotor response to a single cosine force, at constant rotor speeds.

The input uses SI units and the sign convention M a + D v + K q = f,
where D = C + sum(speed_i * G_i). All displacements and velocities start
at zero. A uniform grid includes both endpoints.
"""
from dataclasses import dataclass
from time import perf_counter
import warnings

import numpy as np
from scipy import linalg


class LinearRotor:
    """Dense matrices for a constrained system. Only the mass must be SPD."""

    def __init__(self, mass, stiffness, damping=None, *, gyros=(), speeds=()):
        self.M = np.asarray(mass, dtype=float)
        if self.M.ndim != 2 or not self.M.size or self.M.shape[0] != self.M.shape[1]:
            raise ValueError("M must be a nonempty square matrix.")
        self.n = self.M.shape[0]

        def matrix(values):
            x = np.asarray(values, dtype=float)
            if x.shape != self.M.shape or not np.isfinite(x).all():
                raise ValueError("All matrices must be finite and match M.")
            return x

        if not np.isfinite(self.M).all() or not np.allclose(self.M, self.M.T, rtol=1e-12, atol=0):
            raise ValueError("M must be symmetric and positive definite.")
        try:
            self._factor = linalg.cho_factor(self.M)
        except linalg.LinAlgError as exc:
            raise ValueError("M must be positive definite.") from exc
        self.K = matrix(stiffness)
        self.C = np.zeros_like(self.M) if damping is None else matrix(damping)
        self.D = self.C.copy()
        for gyro, speed in zip(gyros, speeds, strict=True):
            self.D += float(speed) * matrix(gyro)
        if not np.isfinite(self.D).all():
            raise ValueError("Invalid speed-dependent damping matrix.")

    def mass_solve(self, rhs):
        return linalg.cho_solve(self._factor, rhs)


@dataclass
class Response:
    t: np.ndarray
    q: np.ndarray
    v: np.ndarray
    a: np.ndarray
    residual: np.ndarray
    method: str
    preparation_s: float
    solve_s: float


def _propagator(model, force, omega, dt):
    # Add two states c' = -omega*s and s' = omega*c. Their initial state
    # [1, 0] gives a cosine at any frequency, including DC and resonance.
    n = model.n
    generator = np.zeros((2*n + 2, 2*n + 2))
    generator[:n, n:2*n] = np.eye(n)
    generator[n:2*n, :-1] = model.mass_solve(np.column_stack((-model.K, -model.D, force)))
    generator[-2, -1] = -omega
    generator[-1, -2] = omega
    return linalg.expm(dt * generator)


def _newmark_factor(model, dt):
    # beta=1/4, gamma=1/2. D can contain skew terms so LU is required.
    effective = model.M + (dt / 2) * model.D + (dt**2 / 4) * model.K
    with warnings.catch_warnings():
        warnings.simplefilter("error", linalg.LinAlgWarning)
        try:
            return linalg.lu_factor(effective)
        except linalg.LinAlgWarning as exc:
            raise ValueError("Singular Newmark effective matrix.") from exc


def _balance(model, q, v, a, forces):
    """Pointwise relative force imbalance, scaled by all four force norms."""
    error = -forces
    scale = np.linalg.norm(forces, axis=1)
    for history, matrix in ((q, model.K), (v, model.D), (a, model.M)):
        term = history @ matrix.T
        error += term
        scale += np.linalg.norm(term, axis=1)
    return np.linalg.norm(error, axis=1) / np.maximum(scale, np.finfo(float).tiny)


def harmonic_response(model, t, force, omega, *, method):
    """Advance using a single factorization or one matrix exponential per run."""
    start = perf_counter()
    t = np.asarray(t, dtype=float)
    force = np.asarray(force, dtype=float)
    if t.ndim != 1 or t.size < 2 or t[0] != 0 or t[1] <= 0 or not np.isfinite(t).all():
        raise ValueError("Provide a positive uniform time grid starting at zero.")
    dt = t[1]
    if not np.allclose(np.diff(t), dt, rtol=1e-10, atol=0):
        raise ValueError("The time grid must be uniform.")
    if force.shape != (model.n,) or not np.isfinite(force).all() or not np.isfinite(omega):
        raise ValueError("Specify a finite frequency and a force vector matching M.")
    n = model.n
    q, v, a = (np.zeros((t.size, n)) for _ in range(3))
    forces = np.cos(omega * t[:, None]) * force
    if method == "auto":
        transition = _propagator(model, force, omega, dt)
        state = np.zeros(2*n + 2)
        state[-2] = 1
        ready = perf_counter()
        for i in range(1, t.size):
            state = transition @ state
            q[i], v[i] = state[:n], state[n:2*n]
        a[:] = model.mass_solve((forces - v @ model.D.T - q @ model.K.T).T).T
        name = "expm"
    elif method == "newmark":
        factor = _newmark_factor(model, dt)
        a[0] = model.mass_solve(force)
        ready = perf_counter()
        for i in range(1, t.size):
            q_pred = q[i-1] + dt * v[i-1] + (dt**2 / 4) * a[i-1]
            v_pred = v[i-1] + (dt / 2) * a[i-1]
            a[i] = linalg.lu_solve(factor, forces[i] - model.K @ q_pred - model.D @ v_pred)
            q[i] = q_pred + (dt**2 / 4) * a[i]
            v[i] = v_pred + (dt / 2) * a[i]
        name = "newmark"
    else:
        raise ValueError("Choose auto or newmark.")
    elapsed = perf_counter() - ready
    return Response(t, q, v, a, _balance(model, q, v, a, forces), name, ready - start, elapsed)
