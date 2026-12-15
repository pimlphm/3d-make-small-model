"""Time-varying gyro solver compared to the original coupled real equations."""

import numpy as np
from scipy import linalg

from make3d.gyro_transient import _integrate


def test_implicit_complex_system_matches_full_xy_gyro_at_variable_speed():
    m = np.array([[2., .1], [.1, .5]])
    k = np.array([[740., -92.], [-92., 114.]])
    c = np.array([[1.4, -.3], [-.3, .4]])
    j = np.diag([0., .38])
    force = np.array([1., 0.])
    dt = .0025
    t = dt*np.arange(401)
    spin = 20*t + 20*t*t
    phase = 10*t*t + 20*t**3/3
    excitation = (spin**2 - 1j*(20+40*t))*np.exp(1j*phase)
    q, v, _, _, residual = _integrate(m, k, c, j, force, spin, excitation, dt, 1,
                                        np.ones(2), [0, 1], True)
    assert residual < 1e-10
    mm, kk, cc = (linalg.block_diag(a, a) for a in (m, k, c))
    zero = np.zeros_like(j)
    gg = np.block([[zero, j], [-j, zero]])
    z = np.zeros_like(mm)
    identity = np.eye(4)
    mass = linalg.block_diag(identity, mm)
    operators = [np.block([[z, identity], [-kk, -cc-s*gg]]) for s in spin]
    direct = np.zeros((len(spin), 8))
    f = np.hstack((np.zeros((len(t), 4)), excitation.real[:, None]*force, excitation.imag[:, None]*force))
    for i in range(1, len(spin)):
        rhs = (mass+dt*.5*operators[i-1])@direct[i-1] + dt*.5*(f[i-1]+f[i])
        direct[i] = linalg.solve(mass-dt*.5*operators[i], rhs)
    np.testing.assert_allclose(np.hstack((q.real, q.imag, v.real, v.imag)), direct, atol=1e-10)
    coarse = _integrate(m, k, c, j, force, spin, excitation, dt, 2, np.ones(2), [1], False)
    np.testing.assert_allclose(coarse[:, 0], q[::2, 1], atol=1e-10)
