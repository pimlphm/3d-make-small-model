"""Analytical response, unit conversion, untrusted input and real HTTP checks."""
import base64
import io
import json
from pathlib import Path
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile

import numpy as np
import pytest

pytest.importorskip("scipy")
from make3d.fe_response import (import_matrix_upload, load_reviewed_model, parse_rpm,
    preflight_npz, solve_reviewed_response, validate_conditions)
from make3d.studio import create_studio


def upload(**arrays):
    stream = io.BytesIO()
    np.savez_compressed(stream, **(arrays or {"M": np.array([[2.]]), "K": np.array([[8.]]), "C": np.zeros((1, 1))}))
    return {"matrix_base64": base64.b64encode(stream.getvalue()).decode("ascii"),
            "filename": "reviewed.npz", "source_description": "Independently checked numerical fixture; not a CAD-derived engine.",
            "reviewed": True, "si_units_confirmed": True, "dof_units": "translation"}


def imported(tmp_path, **arrays):
    folder = tmp_path / "model"
    manifest = import_matrix_upload(upload(**arrays), folder)
    return folder / "reviewed-matrices.npz", manifest


def test_undamped_sdof_constant_force_matches_closed_form_and_scope(tmp_path):
    matrix, manifest = imported(tmp_path)
    receipt = solve_reviewed_response(matrix, manifest, {"amplitude": 6, "frequency_hz": 0,
        "duration_s": 1, "points": 101, "method": "auto"}, tmp_path / "out")
    with np.load(receipt["files"]["response_npz"], allow_pickle=False) as values:
        np.testing.assert_allclose(values["q"][:, 0], .75 * (1-np.cos(2*values["t"])), atol=1e-12)
        np.testing.assert_allclose(values["v"][:, 0], 1.5 * np.sin(2*values["t"]), atol=1e-12)
    summary = receipt["summary"]
    assert summary["residual_max"] < 1e-12
    assert summary["numerical_pass"]
    assert not summary["cad_to_fe_verified"] and not summary["engineering_verified"] and not summary["physics_verified"]
    assert "时间步收敛" in summary["residual_scope"]
    assert all(Path(path).is_file() for path in receipt["files"].values())


def test_separate_signed_rotor_speeds_are_converted_exactly(tmp_path):
    g1 = np.array([[0., 2.], [-2., 0.]])
    g2 = np.array([[0., 3.], [-3., 0.]])
    c = np.eye(2) * .1
    matrix, _ = imported(tmp_path, M=np.eye(2), K=np.eye(2)*100, C=c, G_R1=g1, G_R2=g2)
    model, checks = load_reviewed_model(matrix, "R1=60,R2=-120")
    np.testing.assert_allclose(model.D, c+2*np.pi*g1-4*np.pi*g2)
    assert checks["rotor_ids"] == ["R1", "R2"]
    with pytest.raises(ValueError, match="每个 G_Rn"):
        load_reviewed_model(matrix, "R1=60")
    assert parse_rpm("-60") == pytest.approx(-2*np.pi)


@pytest.mark.parametrize("arrays,message", [
    ({"M": np.zeros((1, 1)), "K": np.eye(1)}, "positive definite"),
    ({"M": np.eye(2), "K": np.eye(2), "G": np.eye(2)}, "反对称"),
    ({"M": np.eye(1), "K": np.array([[float('nan')]])}, "NaN"),
])
def test_numerically_invalid_matrices_are_rejected(tmp_path, arrays, message):
    matrix, _ = imported(tmp_path, **arrays)
    with pytest.raises(ValueError, match=message):
        load_reviewed_model(matrix)


def test_no_gyro_cannot_silently_claim_nonzero_spin(tmp_path):
    matrix, _ = imported(tmp_path)
    with pytest.raises(ValueError, match="没有 G"):
        load_reviewed_model(matrix, "3000")


def test_archive_header_budget_and_object_arrays_rejected_before_load(tmp_path, monkeypatch):
    matrix = tmp_path / "oversized.npz"
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(header, {"descr": "<f8", "fortran_order": False, "shape": (1000000, 1000000)})
    with zipfile.ZipFile(matrix, "w") as archive:
        archive.writestr("M.npy", header.getvalue())
        archive.writestr("K.npy", header.getvalue())
    monkeypatch.setattr(np, "load", lambda *a, **k: pytest.fail("Budget checks must run before matrix allocation"))
    with pytest.raises(ValueError, match="内存预算"):
        preflight_npz(matrix)
    # An object matrix is rejected from its dtype header, never unpickled.
    obj = tmp_path / "object.npz"
    np.savez(obj, M=np.array([["unsafe"]], dtype=object), K=np.eye(1))
    with pytest.raises(ValueError, match="对象"):
        preflight_npz(obj)


def test_review_units_and_time_output_budget_are_explicit(tmp_path):
    missing = upload(); missing["reviewed"] = False
    with pytest.raises(ValueError, match="已审核"):
        import_matrix_upload(missing, tmp_path / "bad")
    matrix, manifest = imported(tmp_path)
    with pytest.raises(ValueError, match="12 个"):
        validate_conditions({"frequency_hz": 100, "duration_s": 1, "points": 10}, manifest)
    with pytest.raises(ValueError, match="DOF"):
        validate_conditions({"load_dof": 1}, manifest)
    altered = {**manifest, "inspection": {**manifest["inspection"], "source_sha256": "0"*64}}
    with pytest.raises(ValueError, match="哈希"):
        solve_reviewed_response(matrix, altered, {}, tmp_path / "out")


def request(server, path, payload=None, origin=None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}"+path,
        data=json.dumps(payload).encode() if payload is not None else None, headers=headers)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_real_http_worker_download_and_offline_relocation(tmp_path):
    root = tmp_path / "original"
    server = create_studio(root, 0, endpoint="http://127.0.0.1:1")
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        assert request(server, "/api/fe/models", upload(), origin="https://external.invalid")[0] == 403
        code, body = request(server, "/api/fe/models", upload())
        assert code == 201
        model = json.loads(body)
        code, body = request(server, "/api/fe/jobs", {"model_id": model["id"], "amplitude": 6,
            "frequency_hz": 0, "duration_s": 1, "points": 101, "method": "auto"})
        assert code == 202
        identifier = json.loads(body)["id"]
        deadline = time.monotonic()+40
        while time.monotonic() < deadline:
            job = json.loads(request(server, "/api/fe/jobs/"+identifier)[1])
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(.1)
        assert job["status"] == "complete", job
        assert json.loads(request(server, "/api/jobs")[1])["jobs"] == []
        assert job["result"]["scope"] == "imported-matrix-response"
        assert request(server, job["result"]["files"]["response_npz"])[0] == 200
        html = request(server, "/")[1].decode("utf-8")
        assert 'id="fe-workspace"' in html and "核对结构" in html
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=3)
    # The persisted receipt still has original absolute paths. The reopened
    # workspace must rebase only its own job files and verify their hashes.
    migrated = tmp_path / "migrated"
    shutil.copytree(root, migrated)
    reopened = create_studio(migrated, 0, endpoint="http://127.0.0.1:1")
    thread = threading.Thread(target=reopened.serve_forever, daemon=True); thread.start()
    try:
        restored = json.loads(request(reopened, "/api/fe/jobs/"+identifier)[1])
        assert restored["status"] == "complete"
        assert request(reopened, restored["result"]["files"]["response_npz"])[0] == 200
        assert not restored["result"]["engineering_verified"]
    finally:
        reopened.shutdown(); reopened.server_close(); thread.join(timeout=3)
