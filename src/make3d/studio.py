"""Local-only sketch upload and CAD preview application."""

import base64
import binascii
import json
import mimetypes
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import unquote, urlparse
from uuid import uuid4

from .sketch import DEFAULT_MODEL, MAX_IMAGE_BYTES, build_sketch, prepare_image, vision_status


def create_studio(output_dir, port=8768, *, endpoint=None, model=DEFAULT_MODEL):
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    static = Path(__file__).resolve().parent / "static"
    jobs = {}
    lock = RLock()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make3d-sketch")

    def public_result(receipt):
        files = {}
        for key, value in receipt.get("files", {}).items():
            if not isinstance(value, (str, Path)):
                continue
            path = Path(value).resolve()
            if path.is_file() and path.is_relative_to(output_dir):
                files[key] = "/artifacts/" + path.relative_to(output_dir).as_posix()
        receipt_path = Path(receipt.get("receipt", "")).resolve()
        if receipt_path.is_file() and receipt_path.is_relative_to(output_dir):
            files["receipt"] = "/artifacts/" + receipt_path.relative_to(output_dir).as_posix()
        return {"files": files, "spec": receipt.get("spec"), "metrics": receipt.get("metrics", {}),
                "recipe": receipt.get("recipe"), "workflow": receipt.get("workflow"),
                "procedural_tool": receipt.get("procedural_tool"), "parent_job": receipt.get("parent_job"),
                "measured_profile": receipt.get("measured_profile"),
                "profile_measurement": receipt.get("profile_measurement"),
                "structure_graph": receipt.get("structure_graph"), "structure_gate": receipt.get("structure_gate"),
                "geometry_coverage": receipt.get("geometry_coverage"), "skill_ids": receipt.get("skill_ids",[]),
                "concept_only": True, "weights_updated": False}

    # Reload completed runs from this output root so reopening the Studio is inexpensive.
    for receipt_path in list(output_dir.glob("*/sketch-receipt.json"))[-64:]:
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["receipt"] = str(receipt_path)
            if receipt.get("status") == "complete":
                identifier = receipt_path.parent.name
                jobs[identifier] = {"id": identifier, "status": "complete", "message": "已加载本地建模结果",
                                    "created": receipt_path.stat().st_mtime, "result": public_result(receipt)}
        except (ValueError, OSError):
            continue

    def update(identifier, **fields):
        with lock:
            jobs[identifier].update(fields)

    def run(identifier, function):
        update(identifier, status="running")
        try:
            receipt = function(lambda message: update(identifier, message=message))
            update(identifier, status="complete", message="已完成实体校验和导出", result=public_result(receipt))
        except Exception as error:
            update(identifier, status="failed", message=str(error))

    class StudioServer(ThreadingHTTPServer):
        daemon_threads = True

        def server_close(self):
            super().server_close()
            executor.shutdown(wait=False, cancel_futures=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def safe_host(self):
            hostname = urlparse("http://" + self.headers.get("Host", "")).hostname
            return hostname in {"127.0.0.1", "localhost", "::1"}

        def respond(self, status, data):
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def send_file(self, root, relative):
            root = root.resolve()
            target = (root / unquote(relative)).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self.respond(404, {"error": "File not found"})
                return
            payload = target.read_bytes()
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix == ".js":
                content_type = "text/javascript; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if not self.safe_host():
                self.respond(403, {"error": "Local host required"})
                return
            path = urlparse(self.path).path
            if path in {"/", "/index.html"}:
                self.send_file(static, "index.html")
            elif path.startswith("/static/"):
                self.send_file(static, path.removeprefix("/static/"))
            elif path.startswith("/artifacts/"):
                self.send_file(output_dir, path.removeprefix("/artifacts/"))
            elif path == "/health":
                self.respond(200, {"status": "ok", "service": "make3d-studio", "output_root": str(output_dir),
                                   "model": model, "concept_only": True})
            elif path == "/api/model":
                try:
                    self.respond(200, vision_status(endpoint=endpoint, model=model))
                except (RuntimeError, ValueError) as error:
                    self.respond(503, {"error": str(error), "model": model, "vision": False})
            elif path == "/api/jobs":
                with lock:
                    self.respond(200, {"jobs": [{key: value for key, value in job.items() if key != "result"}
                                                for job in sorted(jobs.values(), key=lambda item: item["created"], reverse=True)]})
            elif path == "/api/skills":
                from .skillpack import list_engine_skills
                self.respond(200,{"skills":list_engine_skills(),"weights_updated":False})
            elif path.startswith("/api/jobs/"):
                identifier = path.removeprefix("/api/jobs/")
                with lock:
                    job = jobs.get(identifier)
                    self.respond(200 if job else 404, job or {"error": "Unknown job"})
            else:
                self.respond(404, {"error": "Unknown route"})

        def body(self):
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ValueError("Use application/json.")
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 15 * 1024 * 1024:
                raise ValueError("Request must be no larger than 15 MB.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Request body must be a JSON object.")
            return body

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self.safe_host() or (origin and urlparse(origin).netloc != self.headers.get("Host")):
                self.respond(403, {"error": "Same-origin local requests only"})
                return
            path = urlparse(self.path).path
            if path not in {"/api/jobs", "/api/rebuild", "/api/rebuild-concept"}:
                self.respond(404, {"error": "Unknown route"})
                return
            try:
                with lock:
                    if any(job["status"] in {"queued", "running"} for job in jobs.values()):
                        self.respond(409, {"error": "已有建模任务正在运行，请完成后再提交。"})
                        return
                    if len(jobs) >= 64:
                        oldest = next(iter(jobs))
                        jobs.pop(oldest)
                body = self.body()
                identifier = uuid4().hex
                job_dir = output_dir / identifier
                if path == "/api/jobs":
                    prompt = body.get("prompt", "")
                    if not isinstance(prompt, str) or len(prompt) > 8000:
                        raise ValueError("Drawing instructions must be at most 8000 characters.")
                    encoded = body.get("image_base64")
                    if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE_BYTES * 4 // 3 + 4):
                        raise ValueError("Upload a PNG or JPEG image no larger than 10 MB.")
                    try:
                        data = base64.b64decode(encoded, validate=True)
                    except (binascii.Error, ValueError) as error:
                        raise ValueError("Invalid image encoding.") from error
                    if not data or len(data) > MAX_IMAGE_BYTES:
                        raise ValueError("Upload a PNG or JPEG image no larger than 10 MB.")
                    job_dir.mkdir()
                    image_path = job_dir / "uploaded-sketch"
                    image_path.write_bytes(data)
                    prepare_image(image_path)
                    workflow=body.get('workflow','auto')
                    if workflow not in {'auto','engine','axial','cad'}:
                        raise ValueError('Unsupported sketch workflow')
                    function = lambda progress: build_sketch(image_path, prompt, job_dir,
                                                              progress=progress, endpoint=endpoint, model=model,workflow=workflow)
                elif path == "/api/rebuild-concept":
                    from .concept import (compile_concept_recipe, expand_concept_recipe,
                                          export_concept_recipe, validate_concept_recipe)
                    recipe = validate_concept_recipe(body.get("recipe"))
                    parent_job = body.get("parent_job")
                    inherited_profile = None
                    if parent_job is not None:
                        if not isinstance(parent_job, str) or not 1 <= len(parent_job) <= 96:
                            raise ValueError("Invalid parent job identifier.")
                        with lock:
                            if parent_job not in jobs:
                                raise ValueError("Parent modeling job does not exist in this Studio.")
                            if recipe["model_kind"] == "turbofan":
                                inherited_profile = jobs[parent_job].get("result", {}).get("measured_profile")
                    if inherited_profile is not None:
                        from .sketch_profile import adapt_profile_for_recipe
                        inherited_profile = adapt_profile_for_recipe(inherited_profile, recipe)
                    job_dir.mkdir()

                    def function(progress):
                        progress("正在根据整体尺寸与级数重新生成概念装配")
                        spec = compile_concept_recipe(recipe, profile=inherited_profile)
                        expansion = expand_concept_recipe(recipe)
                        files = (export_concept_recipe(recipe, job_dir / "model", profile=inherited_profile)
                                 if inherited_profile is not None else export_concept_recipe(recipe, job_dir / "model"))
                        receipt_path = job_dir / "sketch-receipt.json"
                        receipt = {
                            "status": "complete", "workflow": "axial_assembly", "recipe": recipe,
                            "expanded_axial_recipe": expansion["axial_recipe"], "spec": spec, "files": files,
                            "measured_profile": inherited_profile,
                            "profile_measurement": {"status": "inherited-from-parent-and-adapted",
                                                    "parent_job": parent_job} if inherited_profile is not None else None,
                            "metrics": {"source": "user-edited-concept-recipe", "weights_updated": False,
                                        "interpretation": "根据你设置的整体尺寸与级数重新生成的概念装配。"},
                            "procedural_tool": {"name": "semantic-machine-concept", "tool_version": 3 if recipe["model_kind"] == "turbofan" else 1,
                                                "neural_reconstruction": False,
                                                "inferred_defaults": expansion["defaults"],
                                                "constraint_corrections": expansion["corrections"],
                                                "preserved_facts": {key: recipe[key] for key in
                                                                    ["length_mm", "diameter_mm", "compressor_stages", "turbine_stages"]}},
                            "parent_job": parent_job, "concept_only": True, "weights_updated": False,
                            "receipt": str(receipt_path),
                        }
                        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False),
                                                encoding="utf-8")
                        return receipt
                else:
                    from .cad import export_cad, validate_cad
                    spec = validate_cad(body.get("spec"))
                    job_dir.mkdir()

                    def function(progress):
                        progress("正在根据编辑后的参数重新构建实体")
                        files = export_cad(spec, job_dir / "model")
                        receipt_path = job_dir / "sketch-receipt.json"
                        receipt = {"status": "complete", "spec": spec, "files": files,
                                   "metrics": {"source": "user-edited-parameters", "weights_updated": False},
                                   "concept_only": True, "weights_updated": False, "receipt": str(receipt_path)}
                        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False),
                                                encoding="utf-8")
                        return receipt

                job = {"id": identifier, "status": "queued", "message": "任务已接收", "created": time.time()}
                with lock:
                    # Check again after image decoding to avoid concurrent submission races.
                    if any(item["status"] in {"queued", "running"} for item in jobs.values()):
                        self.respond(409, {"error": "A modeling job is already running."})
                        return
                    jobs[identifier] = job
                    executor.submit(run, identifier, function)
                self.respond(202, {"id": identifier, "status": "queued"})
            except (ValueError, TypeError, KeyError) as error:
                self.respond(400, {"error": str(error)})

    return StudioServer(("127.0.0.1", port), Handler)


def serve_studio(output_dir, port=8768, *, endpoint=None, model=DEFAULT_MODEL):
    with create_studio(output_dir, port, endpoint=endpoint, model=model) as server:
        print(f"3D Make Studio: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
