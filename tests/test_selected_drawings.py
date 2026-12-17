"""Only an explicit drawing request may project or export a BOM occurrence."""
import base64
from io import BytesIO, StringIO
import json
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

import ezdxf
from PIL import Image

from make3d import studio as implementation


def _request(server, path, fields=None):
    request = Request(f"http://127.0.0.1:{server.server_port}{path}",
                      data=json.dumps(fields).encode() if fields is not None else None,
                      headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=15) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def _json_request(server, path, fields=None, status=200):
    code, body = _request(server, path, fields)
    result = json.loads(body)
    assert code == status, result
    return result


def _wait(check):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        result = check()
        if result["status"] not in ("running", "queued"):
            return result
        sleep(.05)
    raise AssertionError("The Studio job did not complete")


def _sketch_result(folder):
    rows, parts = [], []
    for i, module in enumerate(("风扇总成", "压气机总成", "风扇总成")):
        name = f"tube_{i+1}"
        x = 50 * i
        rows.append({
            "name": name, "group": name, "title": f"套筒{i+1}", "module": module, "operation": "tube",
            "bounds_mm": [[x-15, -15, 0], [x+15, 15, 80]], "volume_mm3": 50000,
        })
        parts.append({
            "name": name, "operation": "tube", "parameters": {"outer_radius": 15, "inner_radius": 4, "height": 80},
            "position": [x, 0, 0], "rotation": [0, 0, 0],
        })
    files = {name: str(folder / f"model.{ext}") for name, ext in (("bom", "json"), ("step", "step"), ("glb", "glb"))}
    Path(files["bom"]).write_text(json.dumps({"units": "mm", "parts": rows}), encoding="utf-8")
    for name in ("step", "glb"):
        Path(files[name]).touch()
    return {"status": "complete", "spec": {"name": "sketch", "parts": parts},
            "files": files, "receipt": str(folder / "sketch-receipt.json")}


def test_sketch_import_lists_then_exports_only_explicit_occurrences(tmp_path, monkeypatch):
    calls = []

    def build(image, prompt, folder, **kwargs):
        calls.append(folder)
        return _sketch_result(folder)

    monkeypatch.setattr(implementation, "build_sketch", build)
    server = implementation.create_studio(tmp_path, 0)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        image = BytesIO()
        Image.new("RGB", (32, 32), "white").save(image, format="PNG")
        result = _json_request(server, "/api/jobs", {"image_base64": base64.b64encode(image.getvalue()).decode()}, status=202)
        job = result["id"]
        root = tmp_path / job
        completed = _wait(lambda: _json_request(server, f"/api/jobs/{job}"))
        assert completed["status"] == "complete", completed
        assert calls == [root]
        assert not (root / "drawings").exists() and not (root / "drawing.json").exists()

        inventory = _json_request(server, "/api/drawing-inventory", {"job": job})
        parts = inventory["parts"]
        assert [item["name"] for item in parts] == ["tube_1", "tube_2", "tube_3"]
        assert [item["module"] for item in parts] == ["风扇总成", "压气机总成", "风扇总成"]
        assert [item["code"].rsplit("-", 1)[1] for item in parts] == ["P0001", "P0002", "P0003"]
        idle = _json_request(server, "/api/drawing-pack", {"job": job, "start": False})
        assert idle["status"] == "idle"
        for nodes in ([], ["tube_3", "missing"]):
            _json_request(server, "/api/drawing-selection", {"job": job, "start": True, "nodes": nodes}, status=400)
        assert not (root / "drawings").exists()

        started = _json_request(server, "/api/drawing-selection", {
            "job": job, "start": True, "nodes": ["tube_3", "tube_1", "tube_3"]
        })
        bundle = _wait(lambda: _json_request(server, "/api/drawing-selection", {"job": job, "batch": started["batch"]}))
        assert (bundle["status"], bundle["done"], bundle["total"]) == ("complete", 2, 2), bundle
        status, archive = _request(server, bundle["href"])
        assert status == 200
        with ZipFile(BytesIO(archive)) as zip_file:
            index = json.loads(zip_file.read("index.json"))
            assert [entry["node"] for entry in index] == ["tube_1", "tube_3"]
            assert [entry["code"] for entry in index] == [parts[0]["code"], parts[2]["code"]]
            assert set(zip_file.namelist()) == {"index.json", "index.html", "BOM.csv",
                                               *(row[ext] for row in index for ext in ("dxf", "svg"))}
            for part in index:
                dxf = ezdxf.read(StringIO(zip_file.read(part["dxf"]).decode(), newline=None))
                assert not dxf.audit().errors and dxf.modelspace().query("DIMENSION")
        sheets = [json.loads(path.read_bytes()) for path in (root / "drawings").glob("*/sheet.json")]
        assert {sheet["node"] for sheet in sheets} == {"tube_1", "tube_3"}
        assert not list((root / "drawings").glob("*/inspection"))

        single = _json_request(server, "/api/drawing-selection", {"job": job, "start": True, "nodes": ["tube_3"]})
        again = _wait(lambda: _json_request(server, "/api/drawing-selection", {"job": job, "batch": single["batch"]}))
        assert again["total"] == 1 and again["href"] != bundle["href"]
        assert len(list((root / "drawings").glob("*/sheet.json"))) == 2
        half = _json_request(server, "/api/drawings", {"job": job, "node": "tube_3", "section_mode": "half"})
        assert half["section_mode"] == "half" and half["code"] == parts[2]["code"] + "-H"
        qc = _json_request(server, "/api/inspection", {"job": job, "node": "tube_3", "section_mode": "half"})
        assert qc["code"] == half["code"] and qc["features"]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
