"""Independent analytical and full two-plane checks of the automatic rotor studies."""

import csv
import hashlib
import io
import json
import math

import numpy as np
import pytest
from scipy import linalg

from make3d.rotor_studies import GRAVITY, rotor_studies_csv, solve_rotor_studies
from make3d.sketch_dynamics import MATERIAL, _combine, _shaft
from make3d.sketch_runup import SHAFT_DOFS


def _beam(radius_mm=12, layout=None, intervals=16):
    return _shaft({"name": "main_shaft", "operation": "cylinder", "position": [0, 0, 0],
                   "parameters": {"height": 1000, "radius": radius_mm}}, intervals, layout)


def _write(path, *parts, legacy=False):
    arrays = _combine(parts)
    if not legacy:
        for key in ("disk_polar_kg_m2", "disk_diametral_kg_m2"):
            arrays[key] = np.concatenate([part[key] for part in parts])
    np.savez_compressed(path, **arrays, dof_order=SHAFT_DOFS)
    return arrays


def _loaded():
    return _beam(layout={"supports": [.125, .875], "steps": [], "disks": [
        {"group": "wheel", "station_m": .401, "mass_kg": 4., "jp_kg_m2": .08, "jd_kg_m2": .046}]})


def test_uniform_shaft_against_beam_theory_and_force_balance(tmp_path):
    path = tmp_path / "shaft.npz"
    beam = _beam(intervals=32)
    _write(path, beam, legacy=True)
    study = solve_rotor_studies(path, {})
    assert study["summary"]["engineering_verified"] is False
    assert study["source_model_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    shaft = study["shafts"][0]
    q = shaft["gravity"]
    rho, young, nu = (MATERIAL[k] for k in ("density_kg_m3", "young_modulus_pa", "poisson_ratio"))
    area = math.pi * .012**2
    inertia = math.pi * .012**4/4
    shear = young / (2*(1+nu))
    correction = 6*(1+nu)/(7+6*nu)
    load = area*rho*GRAVITY
    sag_m = 5*load/(384*young*inertia) + load/(8*correction*shear*area)
    assert q["max_sag_um"] == pytest.approx(sag_m*1e6, rel=.003)
    assert q["sag_um"][0] == q["sag_um"][-1] == 0
    np.testing.assert_allclose(q["reactions_n"], [load/2]*2, rtol=1e-8)
    assert shaft["polar_kg_m2"] == pytest.approx(2*rho*inertia)
    # Slender Euler-Bernoulli limit and exact discrete stationary frequencies.
    expected_hz = math.pi/2*math.sqrt(young*inertia/(rho*area))
    assert shaft["support"]["rigid_hz"] == pytest.approx(expected_hz, rel=.003)
    branches = shaft["campbell"]["branches"]
    np.testing.assert_allclose([b["hz"][0] for b in branches[:3]], beam["frequencies"][::2], rtol=1e-7)
    assert all(b["min_mac"] > .999 for b in branches)
    assert all(b["hz"][-1] > b["hz"][0] for b in branches[:3])
    assert all(b["hz"][-1] < b["hz"][0] for b in branches[3:])
    assert np.all(np.diff(shaft["support"]["first_hz"]) > 0)
    assert shaft["support"]["first_hz"][-1] < shaft["support"]["rigid_hz"]
    assert study["summary"]["max_balance_residual"] < 1e-8
    assert study["summary"]["max_qep_residual"] < 1e-8


def test_loaded_shaft_against_two_plane_gyro_quadratic_and_forced_system(tmp_path):
    """Solve unreduced x/y state space independently of the circular pencil."""
    path = tmp_path / "rotor.npz"
    beam = _loaded()
    arrays = _write(path, beam)
    study = solve_rotor_studies(path, {})
    rotor = study["shafts"][0]
    supports = rotor["support_nodes"]
    assert rotor["support"]["support_stations_m"] == [.125, .875]
    assert len(rotor["support"]["adjacent_at_reference"]) == 4
    # A disk offset from a node must leave the physical moment unchanged.
    assert arrays["disk_diametral_kg_m2"].sum() > .046
    beam_mass = MATERIAL["density_kg_m3"]*math.pi*.012**2
    assert rotor["mass_kg"] == pytest.approx(beam_mass+4.)
    expected_right = (beam_mass*.375 + 4*(.401-.125))*GRAVITY/.75
    assert rotor["gravity"]["reactions_n"][1] == pytest.approx(expected_right, rel=1e-8)
    assert rotor["polar_kg_m2"] == pytest.approx(.08+beam_mass*.012**2/2)
    assert np.all(np.array(rotor["gravity"]["sag_um"])[supports] == 0)

    m, k = beam["M"].toarray(), beam["K"].toarray()
    # Assemble G from individual circular-section elements and a spin disk.
    g = np.zeros_like(m)
    for i, length in enumerate(np.diff(beam["nodes"][:, 2])):
        sx = np.array([4*i+1, 4*i+5])
        g[np.ix_(sx, sx+2)] += (beam_mass * .012**2/2 * length/6) * np.array([[2, 1], [1, 2]])
    at = int(np.argmin(abs(beam["nodes"][:, 2]-.401)))
    g[4*at+1, 4*at+3] += .08
    g -= g.T.copy()
    free = np.setdiff1d(np.arange(len(m)), beam["fixed_dofs"])
    m, k, g = (a[np.ix_(free, free)] for a in (m, k, g))
    speed = study["summary"]["max_rpm"]*math.tau/60
    zero, eye = np.zeros_like(m), np.eye(len(m))
    a = np.block([[zero, eye], [-k, -speed*g]])
    b = np.block([[eye, zero], [zero, m]])
    values, vectors = linalg.eig(a, b)
    disp = vectors[:len(m)][free % 2 == 0]
    positive = np.sum(abs(disp[0::2]+1j*disp[1::2])**2, axis=0)
    negative = np.sum(abs(disp[0::2]-1j*disp[1::2])**2, axis=0)
    for label, mask in (("forward", positive > negative), ("backward", negative > positive)):
        reference = np.sort(values.imag[mask & (values.imag > 0)])[:3]/math.tau
        tracked = sorted(branch["hz"][-1] for branch in rotor["campbell"]["branches"] if branch["whirl"] == label)
        np.testing.assert_allclose(tracked, reference, rtol=2e-6)
    assert rotor["campbell"]["zero_speed"] == "zero_speed_unclassified"
    for crossing in rotor["campbell"]["crossings"]:
        assert crossing["rpm"] == pytest.approx(crossing["hz"]*60, rel=1e-8)
    assert study["summary"]["first_critical_rpm"] == min(
        c["rpm"] for c in rotor["campbell"]["crossings"] if c["whirl"] == "forward")

    eigenvalues, basis = linalg.eigh(k, m)
    c = m @ (basis * (.04*np.sqrt(eigenvalues))) @ basis.T @ m
    u = rotor["unbalance"]
    assert u["amplitude_um"][0] == 0 and u["phase_deg"][0] is None
    index = np.searchsorted(free, 4*u["node"])
    f = np.zeros(len(m), dtype=complex)
    f[index] = rotor["mass_kg"]*1e-6*speed**2
    f[index+2] = -1j*f[index]
    response = linalg.solve(k-speed**2*m + 1j*speed*(c+speed*g), f)
    assert u["amplitude_um"][-1] == pytest.approx(abs(response[index])*1e6, rel=1e-7)
    assert u["phase_deg"][-1] == pytest.approx(-np.angle(response[index], deg=True), abs=1e-5)
    assert u["peak_um"] == max(u["amplitude_um"])


def test_independent_shafts_json_csv_and_changed_model(tmp_path):
    path = tmp_path / "two.npz"
    _write(path, _beam(), _loaded())
    combined = solve_rotor_studies(path, {}, machine_family="axial_fan")
    assert len(combined["shafts"]) == 2
    assert combined["summary"]["max_rpm"] == 1050
    assert combined["summary"]["first_critical_rpm"] is None
    assert combined["shafts"][0]["support_nodes"] == [0, 16]
    assert combined["shafts"][1]["support_nodes"] == [19, 31]
    exported = list(csv.DictReader(io.StringIO(rotor_studies_csv(json.loads(json.dumps(combined, allow_nan=False))))))
    assert {row["mesh_part"] for row in exported} == {"0", "1"}
    assert {row["study"] for row in exported} >= {"campbell", "unbalance_1x", "support", "gravity"}
    assert all(row["whirl"] == "zero_speed_unclassified" for row in exported
               if row["study"] == "campbell" and float(row["rpm"]) == 0)
    _write(path, _beam())
    updated = solve_rotor_studies(path, {}, machine_family="axial_fan")
    assert len(updated["shafts"]) == 1 and updated["shafts"][0] == combined["shafts"][0]
    assert updated["source_model_sha256"] != combined["source_model_sha256"]


def test_unpaired_inertia_and_anisotropy_are_rejected(tmp_path):
    path = tmp_path / "invalid.npz"
    arrays = _write(path, _loaded())
    arrays.pop("disk_polar_kg_m2")
    np.savez_compressed(path, **arrays, dof_order=SHAFT_DOFS)
    with pytest.raises(ValueError, match="惯量"):
        solve_rotor_studies(path, {})
    beam = _beam()
    beam["K"][4, 4] *= 1.001
    _write(path, beam)
    with pytest.raises(ValueError, match="各向同性"):
        solve_rotor_studies(path, {})


def test_overhung_disk_refines_mac_tracking_before_accepting_a_large_step(tmp_path):
    path = tmp_path / "overhang.npz"
    disk = {"group": "test_disk", "station_m": .995, "mass_kg": 200.,
            "jp_kg_m2": 100*.235**2, "jd_kg_m2": 50*.235**2}
    _write(path, _beam(8.75, {"steps": [], "supports": [.125, .875], "disks": [disk]}, intervals=32))
    campbell = solve_rotor_studies(path, {})["shafts"][0]["campbell"]
    assert campbell["tracking_refinements"] > 0
    assert min(branch["min_mac"] for branch in campbell["branches"]) >= .95
    assert np.all(np.diff(campbell["rpm"]) > 0)
    assert len(campbell["crossings"]) == 6
