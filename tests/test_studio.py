import base64
import io
import json
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest
from PIL import Image

from make3d.studio import create_studio


def request(server, path, body=None, headers=None):
    req = Request(f"http://127.0.0.1:{server.server_port}" + path,
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


@pytest.fixture
def studio(tmp_path):
    server = create_studio(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield server
    server.shutdown(); server.server_close(); thread.join(timeout=2)


def image_payload():
    stream = io.BytesIO(); Image.new("RGB", (64, 64), "white").save(stream, format="PNG")
    return {"image_base64": base64.b64encode(stream.getvalue()).decode(), "prompt": "Read the drawing"}


def test_actual_skill_catalog_is_available_without_model_inference(studio):
    code,_,body=request(studio,'/api/skills')
    data=json.loads(body)
    assert code==200 and len(data['skills'])==8
    assert len({s['id'] for s in data['skills']})==8
    assert data['weights_updated'] is False


def test_engine_upload_routes_and_preserves_structure_evidence(studio,monkeypatch):
    seen={}
    def build(image,prompt,output,**kwargs):
        seen.update(kwargs)
        evidence=output/'graph.json';evidence.write_text('{"evidence":"fixture"}')
        return {'spec':{'name':'Engine','parts':[]},'files':{'structure_graph':str(evidence)},
                'structure_graph':{'image_kind':'rendered_cutaway'},
                'structure_gate':{'complete_reconstruction_verified':False},
                'geometry_coverage':{'scale_status':'nominal-unscaled'},'skill_ids':['aero-image-routing']}
    monkeypatch.setattr('make3d.studio.build_sketch',build)
    payload={**image_payload(),'workflow':'engine'}
    code,_,body=request(studio,'/api/jobs',payload)
    assert code==202
    identifier=json.loads(body)['id']
    for _ in range(100):
        job=json.loads(request(studio,'/api/jobs/'+identifier)[2])
        if job['status'] in {'complete','failed'}:break
        time.sleep(.01)
    assert job['status']=='complete' and seen['workflow']=='engine'
    assert job['result']['structure_graph']['image_kind']=='rendered_cutaway'
    assert job['result']['geometry_coverage']['scale_status']=='nominal-unscaled'
    assert request(studio,job['result']['files']['structure_graph'])[0]==200
    assert request(studio,'/api/jobs',{**payload,'workflow':'unsupported'})[0]==400


def test_local_static_ui_and_all_module_imports_are_available(studio):
    code, _, body = request(studio, "/")
    assert code == 200 and "草图建模工作室" in body.decode()
    for asset in ["studio.js", "studio.css", "vendor/three.module.js", "vendor/three.core.js",
                  "vendor/OrbitControls.js", "vendor/GLTFLoader.js", "vendor/BufferGeometryUtils.js"]:
        assert request(studio, "/static/" + asset)[0] == 200
    code, _, body = request(studio, "/health")
    assert code == 200 and json.loads(body)["service"] == "make3d-studio"


def test_test_run_dashboard_uses_only_prepared_local_replay(studio, tmp_path):
    code, _, body = request(studio, "/test-runs")
    assert code == 200 and "实测试车仪表盘" in body.decode()
    for asset in ("test-run.js", "test-run.css"):
        assert request(studio, f"/static/{asset}")[0] == 200
    assert request(studio, "/api/test-bench/replay")[0] == 404

    prepared = tmp_path / "test-bench"
    prepared.mkdir()
    (prepared / "replay.json").write_text('{"schema_version": 1, "trials": []}', encoding="utf-8")
    code, headers, body = request(studio, "/api/test-bench/replay")
    assert code == 200 and headers["Content-Type"].startswith("application/json")
    assert json.loads(body) == {"schema_version": 1, "trials": []}


def test_cross_origin_and_traversal_are_rejected(studio):
    assert request(studio, "/api/jobs", image_payload(), {"Origin": "https://untrusted.example"})[0] == 403
    assert request(studio, "/api/rebuild-concept", {}, {"Origin": "https://untrusted.example"})[0] == 403
    assert request(studio, "/static/%2e%2e/studio.py")[0] == 404
    assert request(studio, "/artifacts/%2e%2e/studio.py")[0] == 404


def test_invalid_upload_is_never_submitted_to_model(studio, monkeypatch):
    calls = []
    monkeypatch.setattr("make3d.studio.build_sketch", lambda *args, **kwargs: calls.append(args))
    assert request(studio, "/api/jobs", {"image_base64": "not base64!"})[0] == 400
    assert request(studio, "/api/jobs", {"image_base64": base64.b64encode(b"arbitrary text").decode()})[0] == 400
    assert not calls


def test_upload_async_result_and_download_are_real_local_files(studio, tmp_path, monkeypatch):
    def build(image, prompt, output, **kwargs):
        assert image.is_file() and prompt == "Read the drawing"
        target = output / "model.glb"; target.write_bytes(b"glTF-test")
        return {"spec": {"name": "FromSketch", "parts": []}, "metrics": {"source": "test-model"},
                "files": {"glb": str(target), "escape": str(tmp_path.parent / "private.txt")}}

    monkeypatch.setattr("make3d.studio.build_sketch", build)
    code, _, body = request(studio, "/api/jobs", image_payload())
    assert code == 202
    identifier = json.loads(body)["id"]
    for _ in range(100):
        _, _, body = request(studio, "/api/jobs/" + identifier); job = json.loads(body)
        if job["status"] in {"complete", "failed"}: break
        time.sleep(.01)
    assert job["status"] == "complete"
    assert request(studio, job["result"]["files"]["glb"])[2] == b"glTF-test"
    assert "escape" not in job["result"]["files"]
    assert json.loads(request(studio, "/api/jobs")[2])["jobs"][0]["id"] == identifier


def test_active_model_job_blocks_another_gpu_submission(studio, monkeypatch):
    release = threading.Event()

    def build(*args, **kwargs):
        release.wait(3)
        raise RuntimeError("Deliberate test stop")

    monkeypatch.setattr("make3d.studio.build_sketch", build)
    try:
        assert request(studio, "/api/jobs", image_payload())[0] == 202
        assert request(studio, "/api/jobs", image_payload())[0] == 409
        assert request(studio, "/api/rebuild-concept", {})[0] == 409
    finally:
        release.set()


def test_historical_shaft_runup_matches_closed_form_unbalance(tmp_path):
    import numpy as np
    from scipy.sparse import eye

    # Two independent midpoint DOFs at 50 Hz provide an exact synchronous solution.
    job = tmp_path / "historical-shaft"
    dynamics = job / "dynamics"
    dynamics.mkdir(parents=True)
    model_file = dynamics / "dynamic-model.npz"
    mass = eye(12, format="csr") * 2.0
    stiffness = mass * (2 * np.pi * 50)**2
    np.savez_compressed(model_file,
                       nodes_m=[[0., 0., 0.], [0., 0., 1.], [0., 0., 2.]],
                       node_part=[0, 0, 0], fixed_dofs=np.setdiff1d(np.arange(12), [4, 6]),
                       support_nodes=[0, 2], dof_order=["x_m", "slope_x_rad", "y_m", "slope_y_rad"],
                       **{f"{name}_{key}": getattr(matrix, key)
                          for name, matrix in (("M", mass), ("K", stiffness))
                          for key in ("data", "indices", "indptr", "shape")})
    (dynamics / "dynamic-report.json").write_text('{"status":"complete","model_type":"shaft-beam"}', encoding="utf-8")
    spec = {"parts": [{"name": "fan_rotor", "operation": "profiled_blade_row",
                       "parameters": {"tip_radius": 500, "count": 24}}]}
    (job / "sketch-receipt.json").write_text(json.dumps({"status": "complete", "spec": spec}), encoding="utf-8")

    pump = tmp_path / "pump-shaft"
    (pump / "dynamics").mkdir(parents=True)
    (pump / "dynamics/dynamic-model.npz").write_bytes(model_file.read_bytes())
    (pump / "dynamics/dynamic-report.json").write_bytes((dynamics / "dynamic-report.json").read_bytes())
    (pump / "sketch-receipt.json").write_text(json.dumps({"status": "complete", "spec": {"parts": []},
                                                         "machine": {"family": "centrifugal_pump"}}), encoding="utf-8")

    generic = tmp_path / "historical-solid"
    (generic / "dynamics").mkdir(parents=True)
    (generic / "dynamics/dynamic-model.npz").write_bytes(b"fixture")
    (generic / "dynamics/dynamic-report.json").write_text('{"status":"complete","model_type":"solid-hex8"}', encoding="utf-8")
    (generic / "sketch-receipt.json").write_text('{"status":"complete"}', encoding="utf-8")

    server = create_studio(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        route = "/api/jobs/historical-shaft/runup"
        status, _, body = request(server, route)
        assert status == 200
        payload = json.loads(body)
        rpm = np.asarray(payload["rpm"])
        omega = 2 * np.pi * rpm / 60
        natural = 2 * np.pi * 50
        unbalance = 6e-6  # Shaft mass from M (6 kg) times the assumed 1 μm eccentricity.
        expected = (unbalance * omega**2) / (2 * (natural**2 - omega**2 + 2j * .02 * natural * omega))
        samples = payload["samples"]
        x = np.array([complex(frame["x_real_m"][1], frame["x_imag_m"][1]) for frame in samples])
        y = np.array([complex(frame["y_real_m"][1], frame["y_imag_m"][1]) for frame in samples])
        np.testing.assert_allclose(x, expected, rtol=1e-10, atol=1e-16)
        np.testing.assert_allclose(y, -1j * expected, rtol=1e-10, atol=1e-16)
        np.testing.assert_allclose(payload["probe_um"], np.abs(expected) * 1e6)
        assert rpm[0] == 0 and 3_000 in rpm and abs(payload["summary"]["peak_rpm"] - 3_000) < 24
        assert payload["summary"]["max_balance_residual"] < 1e-12
        assert payload["summary"]["fan_tip_speed_m_s"] <= 350
        assert payload["summary"]["blade_passing_hz"] == rpm[-1] * 24 / 60
        for kind in ("runup", "transient"):
            code, _, body = request(server, f"/api/jobs/pump-shaft/{kind}")
            assert code == 200
            pump_analysis = json.loads(body)
            assert pump_analysis["summary"]["max_rpm"] == 2900
            assert pump_analysis["summary"]["machine_family"] == "centrifugal_pump"
            assert "KSB Etanorm" in pump_analysis["summary"]["speed_range_basis"]
            trial_rpm = pump_analysis["rpm"] if kind == "runup" else pump_analysis["timeline"]["rpm"]
            assert max(trial_rpm) == 2900
        assert request(server, "/api/jobs/historical-solid/runup")[0] == 422
        assert request(server, "/api/jobs/missing/runup")[0] == 404
        # Cache must not conceal replacement of a historical model's matrix file.
        model_file.write_bytes(b"corrupted")
        assert request(server, route)[0] == 422
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_prior_completed_sketch_receipt_is_restored(tmp_path):
    job = tmp_path / "prior-run"; job.mkdir()
    glb = job / "model.glb"; glb.write_bytes(b"glTF-test")
    (job / "sketch-receipt.json").write_text(json.dumps({"status": "complete", "spec": {"name": "Prior"},
                                                       "metrics": {}, "files": {"glb": str(glb)}}))
    server = create_studio(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        jobs = json.loads(request(server, "/api/jobs")[2])["jobs"]
        assert jobs[0]["id"] == "prior-run"
        restored = json.loads(request(server, "/api/jobs/prior-run")[2])
        assert restored["result"]["files"]["glb"] == "/artifacts/prior-run/model.glb"
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)


def test_migrated_sketch_history_rebases_only_its_own_artifacts_without_editing_receipt(tmp_path):
    job = tmp_path / "user-engine-001"
    model = job / "model"; model.mkdir(parents=True)
    (model / "model.glb").write_bytes(b"glTF-migrated-result")
    (tmp_path / "outside.txt").write_text("outside job")
    old = "Z:/nonexistent-old-root/history/user-engine-001/"
    receipt_path = job / "sketch-receipt.json"
    original = json.dumps({"status": "complete", "spec": {"name": "MovedEngine"}, "files": {
        "glb": old + "model/model.glb", "escape": old + "../outside.txt",
        "ambiguous": "Z:/user-engine-001/archive/user-engine-001/model/model.glb"}}).encode()
    receipt_path.write_bytes(original)
    server = create_studio(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        result = json.loads(request(server, "/api/jobs/user-engine-001")[2])["result"]
        assert result["files"]["glb"] == "/artifacts/user-engine-001/model/model.glb"
        assert request(server, result["files"]["glb"])[2] == b"glTF-migrated-result"
        assert "escape" not in result["files"] and "ambiguous" not in result["files"]
        assert receipt_path.read_bytes() == original
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)


def test_parameter_rebuild_persists_and_restores_edited_model(studio, tmp_path, monkeypatch):
    def export(spec, output, *, part_steps=False):
        assert part_steps
        output.mkdir(parents=True)
        glb = output / "model.glb"; glb.write_bytes(b"glTF-edited-test")
        return {"glb": str(glb)}

    monkeypatch.setattr("make3d.cad.export_cad", export)
    spec = {"name": "EditedPart", "units": "mm", "assumptions": ["User-set dimensions"],
            "parts": [{"name": "Bracket", "operation": "box", "parameters": {"size": [30, 20, 10]},
                       "position": [0, 0, 0], "rotation": [0, 0, 0], "color": [0.4, 0.6, 0.7, 1]}]}
    code, _, body = request(studio, "/api/rebuild", {"spec": spec})
    assert code == 202
    identifier = json.loads(body)["id"]
    for _ in range(100):
        job = json.loads(request(studio, "/api/jobs/" + identifier)[2])
        if job["status"] in {"complete", "failed"}: break
        time.sleep(.01)
    assert job["status"] == "complete"
    stored = json.loads((tmp_path / identifier / "sketch-receipt.json").read_text(encoding="utf-8"))
    assert stored["status"] == "complete" and stored["spec"]["name"] == "EditedPart"
    assert stored["metrics"]["source"] == "user-edited-parameters"
    assert "receipt" in job["result"]["files"]
    reopened = create_studio(tmp_path, 0)
    thread = threading.Thread(target=reopened.serve_forever, daemon=True); thread.start()
    try:
        restored = json.loads(request(reopened, "/api/jobs/" + identifier)[2])
        assert restored["status"] == "complete"
        assert restored["result"]["spec"]["parts"][0]["parameters"]["size"] == [30, 20, 10]
        assert request(reopened, restored["result"]["files"]["glb"])[2] == b"glTF-edited-test"
    finally:
        reopened.shutdown(); reopened.server_close(); thread.join(timeout=2)


def concept_recipe():
    return {"name": "EditedEngine", "model_kind": "turbofan", "length_mm": 720, "diameter_mm": 160,
            "compressor_stages": 3, "turbine_stages": 1,
            "fan_blade_count": 12, "compressor_blade_count": 12, "turbine_blade_count": 12,
            "core_ratio": .5, "shaft_ratio": .05, "rear_ratio": .75,
            "compressor_start_fraction": .22, "compressor_end_fraction": .5,
            "turbine_start_fraction": .72, "turbine_end_fraction": .88,
            "assumptions": ["Illustrative unmeasured internal dimensions"]}


def completed_job(server, identifier):
    for _ in range(100):
        job = json.loads(request(server, "/api/jobs/" + identifier)[2])
        if job["status"] in {"complete", "failed"}:
            return job
        time.sleep(.01)
    raise AssertionError("The small mocked export did not complete")


def test_concept_rebuild_edits_global_values_persists_provenance_and_restores(studio, tmp_path, monkeypatch):
    from make3d.concept import compile_concept_recipe, expand_concept_recipe
    calls = []

    def export(recipe, output):
        calls.append(recipe)
        output.mkdir(parents=True)
        expansion = expand_concept_recipe(recipe)
        payloads = {"model_json": compile_concept_recipe(recipe), "semantic_recipe": recipe,
                    "axial_recipe": expansion["axial_recipe"], "constraint_receipt": {"corrections": expansion["corrections"]}}
        files = {}
        for key, value in payloads.items():
            path = output / (key + ".json"); path.write_text(json.dumps(value))
            files[key] = str(path)
        glb = output / "model.glb"; glb.write_bytes(b"glTF-mocked-concept-edit")
        files["glb"] = str(glb)
        return files

    monkeypatch.setattr("make3d.concept.export_concept_recipe", export)
    monkeypatch.setattr("make3d.studio.build_sketch", lambda *args, **kwargs: pytest.fail("Parameter edits must not call the model"))
    original = concept_recipe()
    code, _, body = request(studio, "/api/rebuild-concept", {"recipe": original})
    assert code == 202
    parent_id = json.loads(body)["id"]
    assert completed_job(studio, parent_id)["status"] == "complete"
    edited = {**original, "length_mm": 900, "diameter_mm": 200, "compressor_stages": 4, "turbine_stages": 2}
    code, _, body = request(studio, "/api/rebuild-concept", {"recipe": edited, "parent_job": parent_id})
    assert code == 202
    identifier = json.loads(body)["id"]
    job = completed_job(studio, identifier)
    assert job["status"] == "complete" and len(calls) == 2
    result = job["result"]
    assert result["recipe"]["length_mm"] == 900 and result["recipe"]["diameter_mm"] == 200
    assert result["recipe"]["compressor_stages"] == 4 and result["recipe"]["turbine_stages"] == 2
    assert result["workflow"] == "axial_assembly" and result["parent_job"] == parent_id
    assert result["metrics"]["source"] == "user-edited-concept-recipe"
    assert result["procedural_tool"]["neural_reconstruction"] is False
    stored = json.loads((tmp_path / identifier / "sketch-receipt.json").read_text(encoding="utf-8"))
    assert stored["expanded_axial_recipe"]["dimensions"]["length"] == 900
    assert {g["kind"]: g["stage_count"] for g in stored["expanded_axial_recipe"]["stage_groups"]} == {
        "fan": 1, "compressor": 4, "turbine": 2}
    assert stored["parent_job"] == parent_id and stored["weights_updated"] is False
    for name in ("semantic_recipe", "axial_recipe", "constraint_receipt"):
        assert request(studio, result["files"][name])[0] == 200
    reopened = create_studio(tmp_path, 0)
    thread = threading.Thread(target=reopened.serve_forever, daemon=True); thread.start()
    try:
        restored = json.loads(request(reopened, "/api/jobs/" + identifier)[2])["result"]
        assert restored["recipe"] == result["recipe"] and restored["parent_job"] == parent_id
        assert restored["procedural_tool"]["preserved_facts"]["diameter_mm"] == 200
    finally:
        reopened.shutdown(); reopened.server_close(); thread.join(timeout=2)


def test_invalid_concept_or_missing_parent_is_rejected_before_export(studio, monkeypatch):
    calls = []
    monkeypatch.setattr("make3d.concept.export_concept_recipe", lambda *args: calls.append(args))
    invalid = concept_recipe(); invalid["compressor_stages"] = -1
    assert request(studio, "/api/rebuild-concept", {"recipe": invalid})[0] == 400
    assert request(studio, "/api/rebuild-concept", {"recipe": concept_recipe(), "parent_job": "../outside"})[0] == 400
    assert calls == []


def test_semantic_edit_inherits_image_contours_and_marks_changed_counts(tmp_path, monkeypatch):
    from pathlib import Path
    from make3d.sketch_profile import extract_axial_profile
    root = Path(__file__).resolve().parents[1]
    recipe = json.loads((root / "examples/generated-engine/semantic-recipe.json").read_text(encoding="utf-8"))
    profile = extract_axial_profile(root / "examples/sketch-engine.png", recipe)
    parent = tmp_path / "image-parent"; parent.mkdir()
    (parent / "sketch-receipt.json").write_text(json.dumps({"status": "complete", "recipe": recipe,
        "measured_profile": profile, "spec": {"name": "Measured"}, "files": {}}), encoding="utf-8")
    exported = []

    def export(value, output, profile=None):
        exported.append(profile)
        output.mkdir(parents=True)
        path = output / "measured-sketch-profile.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        return {"measured_profile": str(path)}

    monkeypatch.setattr("make3d.concept.export_concept_recipe", export)
    monkeypatch.setattr("make3d.studio.build_sketch", lambda *a, **k: pytest.fail("A parameter edit cannot call the model"))
    server = create_studio(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        edited = {**recipe, "length_mm": 1800, "diameter_mm": 900, "compressor_stages": 2, "turbine_stages": 1}
        status, _, body = request(server, "/api/rebuild-concept", {"recipe": edited, "parent_job": "image-parent"})
        assert status == 202
        job = completed_job(server, json.loads(body)["id"])
        assert job["status"] == "complete"
        result = job["result"]
        assert result["profile_measurement"]["status"] == "inherited-from-parent-and-adapted"
        assert result["measured_profile"]["stations"] == profile["stations"]
        assert result["measured_profile"]["image"]["sha256"] == profile["image"]["sha256"]
        assert result["measured_profile"]["normalization"]["length_mm"] == 1800
        assert len(exported[0]["blade_bands"]["compressor"]) == 2
        assert len(exported[0]["blade_bands"]["turbine"]) == 1
        assert "user-count-edit" in exported[0]["blade_evidence"]["compressor"]["method"]
        assert request(server, result["files"]["measured_profile"])[0] == 200
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)


def test_library_validates_machine_type_before_scheduling(studio):
    code,_,data=request(studio,"/api/machines")
    assert code==200
    assert json.loads(data)["families"]["steam_turbine"]=="蒸汽轮机"
    for bad in ({},{"family":"../bad"},{"family":"flywheel","filename":"other"},{"family":[]}):
        assert request(studio,"/api/machines",bad)[0]==400
    assert request(studio,"/api/jobs",{**image_payload(),"family":"unknown"})[0]==400
