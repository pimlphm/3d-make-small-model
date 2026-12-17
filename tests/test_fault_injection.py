"""Cross-check signed-harmonic fault injections in real x/y coordinates."""
import hashlib
import json
import math

import numpy as np
import pytest
from scipy import linalg

from make3d.fault_injection import solve_fault
from make3d.sketch_dynamics import _shaft, _combine
from make3d.sketch_runup import SHAFT_DOFS


def _write(path, count=1, radius=12.):
    beams = [_shaft({"name": "main_shaft", "operation": "cylinder", "position": [0,0,0],
                     "parameters": {"height": 900., "radius": radius+i}}, 12,
                    {"supports": [.075,.825], "steps": [], "disks": [
                        {"group": "wheel", "station_m": .45, "mass_kg": 4.,
                         "jp_kg_m2": .08, "jd_kg_m2": .046}]}) for i in range(count)]
    arrays = _combine(beams)
    for k in ("disk_diametral_kg_m2", "disk_polar_kg_m2"):
        arrays[k] = np.concatenate([b[k] for b in beams])
    np.savez_compressed(path, **arrays, dof_order=SHAFT_DOFS)
    return beams[0]


def _direct(beam, case, h, point, fx, fy, *, softened=False):
    """Assemble the 4-DOF/node equations without circular decomposition."""
    m, k = (beam[key].toarray() for key in ("M", "K"))
    free = np.setdiff1d(np.arange(len(m)), beam["fixed_dofs"])
    w, b = linalg.eigh(k[np.ix_(free, free)], m[np.ix_(free, free)])
    c = np.zeros_like(m)
    dual = m[np.ix_(free, free)] @ b
    c[np.ix_(free,free)] = (dual * (.04*np.sqrt(w))) @ dual.T
    g = np.zeros_like(m)
    polar = 2*m[1::4,1::4]+np.diag(beam["disk_polar_kg_m2"]-2*beam["disk_diametral_kg_m2"])
    g[1::4,3::4], g[3::4,1::4] = polar, -polar
    p = case["parameters"]
    if softened:
        i = 4*p["support_node"]+2
        k[i,i] += p["support_stiffness_n_m"]
        c[i,i] += p["support_damping_ns_m"]
        free = np.r_[free,i]
    speed = math.tau * case["rpm"]/60
    d = k - (h*speed)**2*m + 1j*h*speed*(c+speed*g)
    q = np.zeros(len(m), complex)
    f = q.copy()
    f[4*point], f[4*point+2] = fx, fy
    q[free] = linalg.solve(d[np.ix_(free,free)], f[free])
    return np.array([q[::4], q[2::4]]) * 1e6


@pytest.mark.parametrize("fault", ["healthy","unbalance","misalignment","support"])
def test_fault_matches_coupled_cartesian_fe(tmp_path, fault):
    path = tmp_path/"beam.npz"
    beam = _write(path)
    case = solve_fault(path, {}, fault=fault, rpm=2400)
    params = case["parameters"]
    a = case["animation"]
    f = params.get("force_n", params["baseline_force_n"])
    response = _direct(beam,case,1,case["probe_node"],f,-1j*f,softened=fault=="support")
    orbit = np.exp(1j*np.asarray(a["phase_rad"]))[None,:,None]
    xy = response[:,None,:]*orbit
    if fault=="misalignment":
        second = _direct(beam,case,2,params["load_node"],params["force_2x_n"],0)
        xy += second[:,None,:]*orbit**2
        assert case["injected"]["orders_um"][1] > 0.
    if fault=="support":
        y = case["injected"]["support_peak_um"]
        assert case["healthy"]["support_peak_um"] == 0
        assert y == pytest.approx(abs(response[1,params["support_node"]]), rel=1e-7)
        assert y > 0 and params["support_force_delta_n"] != 0
    np.testing.assert_allclose([a["x_um"],a["y_um"]],xy.real,atol=1e-7,rtol=1e-7)
    assert case["quality"]["max_balance_residual"] < 1e-7
    assert case["source_model_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    json.dumps(case, allow_nan=False)


def test_contact_closure_and_sensor_spectrum(tmp_path):
    path = tmp_path/"rotor.npz"
    beam = _write(path)
    case = solve_fault(path, {}, fault="rub", severity=.8, rpm=2400)
    p, a, out = case["parameters"], case["animation"], case["injected"]
    assert 0 < p["contact_fraction"] < 1
    assert case["quality"]["contact_relative_residual"] < 1e-8
    xy = np.array([a["x_um"], a["y_um"]])
    node = case["probe_node"]
    coeff = np.fft.rfft(xy,axis=1,norm="forward")
    x = np.fft.irfft(coeff[0,:,node],n=512,norm="forward") * 1e-6
    normal = p["contact_stiffness_n_m"] * np.maximum(0,x-p["gap_um"]*1e-6)
    assert np.max(normal) == pytest.approx(p["contact_peak_n"],rel=1e-7)
    force = np.fft.rfft(normal,norm="forward")
    for h in (0,1,2,7):
        load = p["baseline_force_n"] if h==1 else 0
        factor = 2 if h else 1
        direct = _direct(beam,case,h,node,load-factor*force[h],-1j*load-factor*force[h]*p["friction"])
        np.testing.assert_allclose(factor*coeff[:,h,:],direct,atol=1e-7,rtol=1e-7)
    series = np.hypot(out["x_um"],out["y_um"])
    assert out["rms_um"] == pytest.approx(np.sqrt(np.mean(series**2)))
    assert out["peak_um"] == pytest.approx(series.max())
    np.testing.assert_allclose(np.sqrt(2)*np.linalg.norm(coeff[:,1:13,node],axis=0),out["orders_um"])
    np.testing.assert_allclose(case["frequency_hz"],40*np.arange(1,13))
    assert len(case["time_s"]) == 256 and len(a["time_s"]) == 64


def test_reset_cache_and_independent_shaft(tmp_path):
    path = tmp_path/"rotor.npz"
    _write(path,count=2)
    before = path.read_bytes()
    ref = solve_fault(path,{},fault="healthy",shaft=1)
    shot = solve_fault(path,{},fault="unbalance",shaft=1,severity=.5)
    assert shot["injected"]["rms_um"] == pytest.approx(ref["healthy"]["rms_um"]*8.5)
    mask = np.asarray(ref["animation"]["mesh_parts"])==0
    np.testing.assert_array_equal(np.array(ref["animation"]["x_um"])[:,mask],
                                  np.array(shot["animation"]["x_um"])[:,mask])
    for fault in ("support","rub","misalignment","unbalance"):
        reset = solve_fault(path,{},fault=fault,shaft=1,severity=0)
        assert reset["injected"] == reset["healthy"]
        assert reset["animation"] == ref["animation"]
    assert path.read_bytes()==before
    _write(path,count=2,radius=16)
    changed = solve_fault(path,{},fault="healthy",shaft=1)
    assert changed["source_model_sha256"] != ref["source_model_sha256"]
    assert changed["healthy"]["rms_um"] != ref["healthy"]["rms_um"]


@pytest.mark.parametrize("bad", [
    {"severity": True}, {"severity": -1}, {"severity": float("nan")}, {"severity":1.1},
    {"shaft":-1}, {"shaft":1}, {"shaft":True}, {"fault":[]}, {"fault":"synthetic"},
    {"rpm":1e9}, {"rpm":0}, {"rpm":"2000"}, {"rpm":float("inf")},
])
def test_invalid_cases(tmp_path,bad):
    path = tmp_path/"rotor.npz"
    _write(path)
    with pytest.raises(ValueError):
        solve_fault(path,{},**bad)
