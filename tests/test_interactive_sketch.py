"""The desktop fast path must preserve source evidence and on-demand drawings."""
import base64
from io import BytesIO
import json
from pathlib import Path
import threading
from time import monotonic, sleep
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest
from PIL import Image, ImageDraw, features

from make3d.fast_sketch import normalize_upload, inferred_axial_recipe, interactive_sketch
from make3d.studio import create_studio


def _source(fmt):
    stream=BytesIO()
    im=Image.new("RGB",(320,160),"white")
    d=ImageDraw.Draw(im)
    d.line([(21,21),(283,25),(289,138),(145,126),(20,127),(21,25)],width=4,fill="#17316b")
    d.ellipse((50,52,90,92),outline="black",width=3)
    im.save(stream,format=fmt)
    return stream.getvalue()


@pytest.mark.parametrize("fmt",["JPEG","PNG","BMP","GIF","WEBP","TIFF"])
def test_supported_image_input(fmt):
    if fmt=="WEBP" and not features.check("webp"):
        pytest.skip("WebP decoder missing")
    raw=_source(fmt)
    normalized=normalize_upload(raw)
    with Image.open(BytesIO(normalized)) as im:
        assert im.size==(320,160)
        assert im.format in ("JPEG","PNG")


def test_bad_input_and_no_inference_for_blank(tmp_path):
    with pytest.raises(ValueError):
        normalize_upload(b"random text")
    path=tmp_path/"blank.png"
    Image.new("L",(180,120),255).save(path)
    with pytest.raises(ValueError,match="线条"):
        interactive_sketch(path,"",tmp_path)
    assert not (tmp_path/"sketch-receipt.json").exists()


def test_vision_failure_preserves_auditable_profile(tmp_path,monkeypatch):
    def fail(*args,**kwargs):
        raise TimeoutError("Offline")
    monkeypatch.setattr("make3d.axial_sketch.classify_sketch",fail)
    path=tmp_path/"input.png"
    path.write_bytes(_source("PNG"))
    preview=[]
    r=interactive_sketch(path,"",tmp_path,detailed=True,on_preview=preview.append)
    assert preview and r["workflow"]=="universal_sketch"
    assert "vision:TimeoutError" in r["metrics"]["routing"]
    assert Path(r["files"]["glb"]).read_bytes().startswith(b"glTF")
    assert (tmp_path/"sketch-receipt.json").is_file()
    assert not list(tmp_path.rglob("sheet.dxf"))


def test_bilateral_row_detection_and_preview(tmp_path):
    import trimesh
    from make3d.assembly_preview import axial_preview
    from make3d.concept import compile_concept_recipe
    p=Path(__file__).parents[1]/"examples/sketch-engine.png"
    assert inferred_axial_recipe(Path(__file__).parents[1]/"examples/sketch-bracket.png") is None
    recipe,profile=inferred_axial_recipe(p)
    assert recipe["compressor_stages"]==4 and recipe["turbine_stages"]==2
    assert profile["axis"]["bilateral_coverage"]>=.90
    spec=compile_concept_recipe(recipe,profile=profile)
    mesh=trimesh.load(axial_preview(spec,tmp_path),force="scene")
    assert set(mesh.graph.nodes_geometry)=={item["name"] for item in spec["parts"]}
    assert all(body.is_watertight and body.is_winding_consistent for body in mesh.geometry.values())
    assert mesh.extents[2]*1000==pytest.approx(recipe["length_mm"],abs=.01)
    assert not list(tmp_path.glob("*.step"))


def _invoke(base,route,body=None):
    req=Request(base+route,None if body is None else json.dumps(body).encode(),
                headers={"Content-Type":"application/json"})
    try:
        with urlopen(req,timeout=10) as result:
            return result.status,json.load(result)
    except HTTPError as exc:
        return exc.code,json.load(exc)


def test_submit_reuse_and_ready_before_dynamics(tmp_path,monkeypatch):
    release=threading.Event()
    def build(path,prompt,folder,**options):
        assert options["interactive"] and path.read_bytes().startswith(b"\x89PNG")
        files={}
        for key in ("glb","bom","step"):
            f=folder/("model."+key)
            f.write_bytes(b"test")
            files[key]=str(f)
        out=folder/"sketch-receipt.json"
        item=dict(status="complete",spec={"parts":[]},receipt=str(out),files=files)
        out.write_text(json.dumps(item),encoding="utf8")
        return item
    def worker(command,**kw):
        from types import SimpleNamespace
        assert kw["env"]["MAKE3D_DEFER_RUNS"]=="1"
        assert release.wait(10)
        folder=Path(command[-1])
        (folder/"dynamic-report.json").write_text(json.dumps(dict(status="complete",model_type="solid-hex8")))
        (folder/"dynamic-model.npz").write_bytes(b"test")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr("make3d.studio.build_sketch",build)
    monkeypatch.setattr("make3d.studio.subprocess.run",worker)
    body={"image_base64":base64.b64encode(_source("BMP")).decode()}
    with create_studio(tmp_path,0) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        base=f"http://127.0.0.1:{server.server_port}"
        try:
            status,job=_invoke(base,"/api/jobs",body)
            key=job["id"]
            assert status==202
            route="/api/jobs/"+key
            deadline=monotonic()+8
            while monotonic()<deadline:
                _,job=_invoke(base,route)
                if job.get("model_ready"): break
                sleep(.04)
            assert job["status"]=="running" and job["result"]["files"]["glb"]
            assert "result" not in _invoke(base,route+"?brief")[1]
            assert "result" not in _invoke(base,"/api/jobs")[1]["jobs"][0]
            release.set()
            while monotonic()<deadline:
                _,job=_invoke(base,route)
                if job["status"]=="complete": break
                sleep(.04)
            assert job["status"]=="complete"
            assert _invoke(base,"/api/jobs",body)[1]["reused"]
            assert _invoke(base,"/api/faults",{"job":key,"fault":"rub"})[0]==400
            assert not (tmp_path/key/"drawing.json").exists()
        finally:
            release.set()
            server.shutdown()
