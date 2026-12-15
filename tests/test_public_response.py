"""Closed-form solution checks for the public constant-speed integrators."""
import numpy as np
import pytest

pytest.importorskip("scipy")
from make3d.matrix_response import LinearRotor, harmonic_response


def test_exact_resonance_requires_no_inverse_dynamic_stiffness():
    t = np.linspace(0, 2, 401)
    omega = 4.0
    model = LinearRotor([[1.0]], [[omega**2]])
    motion = harmonic_response(model, t, [1.0], omega, method="auto")
    exact = t * np.sin(omega*t) / (2*omega)
    np.testing.assert_allclose(motion.q[:, 0], exact, atol=1e-12)
    assert motion.residual.max() < 1e-12


@pytest.mark.parametrize("rate", [-3., 3.])
def test_gyroscopic_drift_and_newmark_refinement(rate):
    # A constant unit force on X in a free two-DOF gyroscopic system.
    model = LinearRotor(np.eye(2), np.zeros((2, 2)),
                        gyros=[[[0., -1.], [1., 0.]]], speeds=[rate])
    errors = []
    for points in (101, 201):
        t = np.linspace(0, 1, points)
        angle = rate * t
        exact = np.column_stack((1 - np.cos(angle), np.sin(angle) - angle)) / rate**2
        exact_run = harmonic_response(model, t, [1., 0.], 0, method="auto")
        np.testing.assert_allclose(exact_run.q, exact, atol=1e-12)
        run = harmonic_response(model, t, [1., 0.], 0, method="newmark")
        errors.append(np.max(np.abs(run.q - exact)))
        assert run.residual.max() < 1e-12
    assert 3.9 < errors[0]/errors[1] < 4.1


def test_refuse_nonsymmetric_mass_and_nonuniform_time():
    with pytest.raises(ValueError, match="symmetric"):
        LinearRotor([[1., 0.], [.1, 2.]], np.eye(2))
    model = LinearRotor([[1.]], [[1.]])
    with pytest.raises(ValueError, match="uniform"):
        harmonic_response(model, [0., .1, .3], [1.], 1., method="auto")
