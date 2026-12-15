"""Analytical checks for the simulated run-up time axis and modal integration."""
import math

import numpy as np
import pytest

from make3d.sketch_runup import preview_speed_range
from make3d.sketch_transient import _oscillator, speed_schedule


def test_preview_speed_range_shares_machine_limits_and_legacy_fan_cap():
    by_machine = {"centrifugal_pump": 2900, "electric_motor": 1500, "axial_fan": 1050,
                  "industrial_gas_turbine": 3000, "centrifugal_compressor": 6000}
    assert {key: preview_speed_range(machine_family=key)[0] for key in by_machine} == by_machine
    assert preview_speed_range()[0] == 24000
    assert preview_speed_range(.5533726626994723)[0] == 6039
    assert preview_speed_range(.35, machine_family="axial_fan")[0] == 1050
    assert preview_speed_range(10, machine_family="axial_fan")[0] == 334


def test_schedule_acceleration_and_phase_agree_at_each_runup_boundary():
    t = np.linspace(0, 10.5, 21001)
    maximum_rpm = 12000.0
    maximum_speed = 2 * math.pi * maximum_rpm / 60
    _, rpm, omega, alpha, angle = speed_schedule(t, maximum_rpm)
    boundary = [0, 1500, 8500, 11500, 18000, 21000]
    np.testing.assert_allclose(rpm[boundary], maximum_rpm*np.array([0, .15, 1, 1, 0, 0]))
    np.testing.assert_allclose(alpha[boundary], 0.0, atol=1e-9)
    np.testing.assert_allclose(omega, 2*math.pi*rpm/60, rtol=1e-13, atol=1e-12)
    # Each symmetric ramp accumulates the exact integral of its mean endpoint speeds.
    speed_integrals = [0, .75*.075, 3.5*.575, 1.5, 3.25*.5, 0]
    np.testing.assert_allclose(angle[boundary], np.cumsum(speed_integrals)*maximum_speed, rtol=1e-12, atol=1e-10)
    np.testing.assert_allclose(np.gradient(angle, t), omega, atol=.0002, rtol=2e-5)
    assert np.all(np.diff(angle) >= 0)


def test_modal_integrator_matches_closed_form_for_ramping_load():
    natural = 2*math.pi*23
    dt = .001
    t = np.arange(801)*dt
    intercept, slope = 3.0, -2.0
    q, velocity = _oscillator(intercept+slope*t, natural, dt)

    # Unit modal mass and 2% damping. Linear load interpolation is exact for
    # this case, so the homogeneous plus particular solution is the reference.
    delta = .02*natural
    damped = math.sqrt(natural**2-delta**2)
    particular = (intercept+slope*t)/natural**2 - 2*delta*slope/natural**4
    a = -particular[0]
    b = (delta*a-slope/natural**2)/damped
    cosine, sine = np.cos(damped*t), np.sin(damped*t)
    decay = np.exp(-delta*t)
    exact_q = particular + decay*(a*cosine+b*sine)
    exact_velocity = slope/natural**2 + decay*((damped*b-delta*a)*cosine-(damped*a+delta*b)*sine)
    np.testing.assert_allclose(q, exact_q, atol=2e-13, rtol=2e-8)
    np.testing.assert_allclose(velocity, exact_velocity, atol=2e-12, rtol=2e-8)


def test_modal_motion_carries_through_spin_stop_and_loses_energy_in_free_decay():
    natural = 2*math.pi*33
    dt = .0005
    t = np.arange(5001)*dt
    cutoff = 850
    force = np.sin(2*math.pi*29*t)
    force[cutoff:] = 0
    q, velocity = _oscillator(force, natural, dt)
    energy = (natural**2*q**2 + velocity**2)/2
    assert energy[cutoff] > 0
    assert energy[-1] < energy[cutoff]*1e-4
    assert np.all(np.diff(energy[cutoff:]) <= energy[cutoff]*1e-10)
    assert q[0] == pytest.approx(0, abs=1e-16)
    assert velocity[0] == pytest.approx(0, abs=1e-16)
