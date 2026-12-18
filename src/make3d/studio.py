"""Local-only sketch upload and CAD preview application."""

import base64
import binascii
import hashlib
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import unquote, urlparse
from uuid import uuid4
from zipfile import BadZipFile

# Small dense rotor systems are latency bound. Avoid BLAS oversubscription
# in the interactive server while keeping explicit administrator settings.
for _key in ("OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","OMP_NUM_THREADS"):
    os.environ.setdefault(_key,"1")

from .sketch import DEFAULT_MODEL, MAX_IMAGE_BYTES, build_sketch, vision_status


def create_studio(output_dir, port=8768, *, endpoint=None, model=DEFAULT_MODEL):
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    static = Path(__file__).resolve().parent / "static"
    jobs = {}
    # Same-session, immutable input identity. Never reuse modified recipes or
    # copy annotations from a different upload. Keep only live job references.
    recent_inputs = {}
    fault_lock = RLock()
    analysis_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make3d-analysis")
    analysis_tasks = {}
    def warm_geometry():
        # Load shared native libraries during the first idle page render.
        # No model, CAD document or inference task is started here.
        import cadquery
        import scipy.ndimage
        import trimesh
    warmup = []
    lock = RLock()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make3d-sketch")
    from .fe_studio import FEWorkspace
    fe_workspace = FEWorkspace(output_dir)
    from .blade_studio import BladeWorkspace
    blade_workspace = BladeWorkspace(output_dir)

    def public_dynamics(job_root):
        if job_root is None:
            return None
        folder = job_root / "dynamics"
        report_path = folder / "dynamic-report.json"
        matrix_path = folder / "dynamic-model.npz"
        failure_path = folder / "dynamic-status.json"
        if not folder.is_dir():
            return None
        try:
            if failure_path.is_file():
                failure = json.loads(failure_path.read_text(encoding="utf-8"))
                if isinstance(failure.get("message"), str):
                    return {"status": "failed", "message": failure["message"]}
            if not report_path.is_file() or not matrix_path.is_file():
                return {"status": "failed", "message": "有限元模型记录未完整保存，可查看已生成的三维装配。"}
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if report.get("status") != "complete":
                raise ValueError("Incomplete finite element report")
        except (AttributeError, ValueError, OSError):
            return {"status": "failed", "message": "无法读取有限元模型记录，可查看已生成的三维装配。"}
        files = {"model_npz": matrix_path, "report_json": report_path}
        if report.get("rotor_parts"):
            files["parts_json"] = folder/"rotor-parts.json"
            try:
                parts = json.loads(files["parts_json"].read_bytes())
                shafts = {p["cad_part"]:i for i,p in enumerate(report["components"])}
                if parts["source_step_sha256"] == report["source_step_sha256"]:
                    report["motion_groups"] = {
                        row["group"]: {"shaft":shafts[row["shaft"]], "z":row.get("station_m"),
                                       "beam":row["method"].startswith("distributed-")}
                        for row in parts["solids"] if row["role"] == "rotating"}
            except (KeyError, ValueError, TypeError, OSError):
                report.pop("motion_groups", None)
        if (report.get("analyses") or {}).get("studies", {}).get("status") == "complete":
            files.update(studies_csv=folder/"studies.csv", studies_json=folder/"studies.json")
        return {**report, "files": {key: "/artifacts/" + path.relative_to(output_dir).as_posix()
                                     for key, path in files.items() if path.is_file()}}

    def public_result(receipt):
        files = {}
        receipt_path = Path(receipt.get("receipt", "")).resolve()
        job_root = receipt_path.parent if receipt_path.is_file() and receipt_path.is_relative_to(output_dir) else None
        for key, value in receipt.get("files", {}).items():
            if not isinstance(value, (str, Path)):
                continue
            path = Path(value).resolve()
            if not path.is_file() or not path.is_relative_to(output_dir):
                # Historical receipts keep their original absolute paths. On
                # migration, relocate only the uniquely matching job's tail;
                # never require or copy from the old drive, or edit the receipt.
                if job_root is None:
                    continue
                parts = Path(value).parts
                matches = [index for index, part in enumerate(parts) if part == job_root.name]
                if len(matches) != 1:
                    continue
                candidate = job_root.joinpath(*parts[matches[0]+1:]).resolve()
                if not candidate.is_relative_to(job_root) or not candidate.is_file():
                    continue
                path = candidate
            if path.is_file() and path.is_relative_to(output_dir):
                files[key] = "/artifacts/" + path.relative_to(output_dir).as_posix()
        if receipt_path.is_file() and receipt_path.is_relative_to(output_dir):
            files["receipt"] = "/artifacts/" + receipt_path.relative_to(output_dir).as_posix()
        sheet=None
        if job_root and (job_root/"drawing.json").is_file():
            try:
                cached=json.loads((job_root/"drawing.json").read_bytes())
                paths={k: (output_dir/cached[k].removeprefix("/artifacts/")).resolve() for k in ("dxf","svg")}
                if cached.get("drafting",{}).get("format")=="A3-GB-01" and all(
                        p.is_relative_to(job_root) and p.is_file() for p in paths.values()):
                    sheet=cached
                    files.update(engineering_dxf=sheet["dxf"],engineering_svg=sheet["svg"])
            except (OSError,TypeError,ValueError,KeyError,AttributeError):
                pass
        return {"files": files, "drawing":sheet, "spec": receipt.get("spec"), "metrics": receipt.get("metrics", {}),
                "dynamics": public_dynamics(job_root),
                "load_paths": receipt.get("load_paths") or (receipt.get("machine") or {}).get("load_paths", []),
                "recipe": receipt.get("recipe"), "workflow": receipt.get("workflow"), "machine": receipt.get("machine"),
                "hand_profile": receipt.get("hand_profile"),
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

    def build_dynamics(identifier, receipt):
        job_dir = output_dir / identifier
        receipt_path = job_dir / "sketch-receipt.json"
        step = receipt.get("files", {}).get("step")
        if not step or not receipt_path.is_file() or not Path(step).is_file():
            return
        update(identifier, message="实体已生成，正在组装有限元、计算模态与运行响应")
        folder = job_dir / "dynamics"
        environment = os.environ.copy()
        environment.update({key: "1" for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")})
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["MAKE3D_DEFER_RUNS"] = "1"
        command = [sys.executable, "-B", "-m", "make3d.sketch_dynamics", str(receipt_path), str(folder)]
        try:
            folder.mkdir(exist_ok=True)
            with (folder / "worker-error.log").open("w", encoding="utf-8") as errors:
                process = subprocess.run(command, env=environment, stdout=subprocess.DEVNULL, stderr=errors,
                                         timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if process.returncode == 0 and (folder / "dynamic-report.json").is_file():
                return
            failure_path = folder / "dynamic-error.json"
            details = json.loads(failure_path.read_text(encoding="utf-8")) if failure_path.is_file() else {}
            message = details.get("message") or "有限元计算未完成，请查看本地计算记录。"
        except subprocess.TimeoutExpired:
            message = "自动有限元网格或模态计算超出 180 秒，已保留生成的 CAD。"
        except (AttributeError, OSError, ValueError):
            message = "无法完成自动有限元计算，请查看本地计算记录。"
        failure = {"status": "failed", "message": message}
        try:
            (folder / "dynamic-status.json").write_text(json.dumps(failure, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return failure

    packs = {}
    selected_packs = {}
    pack_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make3d-drawings")

    def request_pack(identifier, receipt, folder, start, choices):
        from .inspection_batch import pack
        def work():
            def progress(done, total):
                with lock:
                    packs[identifier].update(done=done, total=total)
            try:
                data = pack(receipt, folder, progress, choices)
                with lock:
                    packs[identifier].update(data, status="complete",
                        href="/artifacts/"+identifier+"/"+data["file"])
            except Exception as exc:
                with lock:
                    packs[identifier].update(status="failed", error=str(exc))
        with lock:
            current = packs.get(identifier)
            if current is None and not start:
                return dict(status="idle", done=0, total=0)
            if start and (current is None or current["status"] != "running"):
                packs[identifier] = dict(status="running", done=0, total=0)
                pack_executor.submit(work)
            return packs[identifier].copy()

    def request_selected_pack(identifier, receipt, folder, request, choices):
        from .selected_drawings import export_selection, select_instances

        if request.get("start") is not True:
            token = request.get("batch")
            with lock:
                state = selected_packs.get((identifier, token)) if isinstance(token, str) else None
                if state is None:
                    raise ValueError("未找到该批选中图纸。")
                return state.copy()

        parts = select_instances(receipt, request.get("nodes"))
        token = uuid4().hex
        key = identifier, token

        def work():
            def progress(done, total):
                with lock:
                    selected_packs[key].update(done=done, total=total)
            try:
                result = export_selection(receipt, folder, parts, options=choices, progress=progress)
                with lock:
                    selected_packs[key].update(status="complete", href=f"/artifacts/{identifier}/{result['file']}")
            except Exception as exc:
                with lock:
                    selected_packs[key].update(status="failed", error=str(exc))

        with lock:
            state = dict(status="running", batch=token, done=0, total=len(parts))
            selected_packs[key] = state
            pack_executor.submit(work)
            return state.copy()

    recent_axial_projector = None

    def render_drawing(identifier, result, request, route="/api/drawings"):
        nonlocal recent_axial_projector
        folder=(output_dir/identifier).resolve()
        if folder.parent!=output_dir:
            raise ValueError("任务目录无效")
        files={}
        required = ("bom",) if route == "/api/drawing-inventory" else ("glb","bom","step","parts_zip")
        for name in required:
            href=result["files"].get(name,"")
            if name == "parts_zip" and not href:
                continue
            path=(output_dir / href.removeprefix("/artifacts/")).resolve()
            if not path.is_relative_to(folder) or not path.is_file():
                raise ValueError("此任务缺少建模文件，请重新导入")
            files[name]=path
        receipt = {**result, "files": files}
        if route == "/api/drawing-inventory":
            from .fleet_catalog import drawing_inventory
            return drawing_inventory(receipt)
        mode = request.get("section_mode")
        if mode not in (None, "full", "half"):
            raise ValueError("请选择轴向全剖或轴向半剖")
        choices_path = folder/(f"drawing-{mode}-choices.json" if mode and route in ("/api/drawings", "/api/inspection")
                               else "drawing-choices.json")
        def read_choices():
            return json.loads(choices_path.read_bytes()) if choices_path.exists() else {}
        with lock:
            choices = read_choices()
        if route == "/api/drawing-pack":
            return request_pack(identifier, receipt, folder, request.get("start") is True, choices)
        if route == "/api/drawing-selection":
            return request_selected_pack(identifier, receipt, folder, request, choices)
        from .engineering_drawing import drawing
        node = request.get("node")
        group = request.get("group")
        from .drafting import section_orientation
        axis,angle = (0,0)
        if mode and node is None and group is None:
            axis,angle = section_orientation(request.get("section_axis",0),request.get("section_angle",0))
        choice = node if isinstance(node,str) else f"group:{group}" if mode and group else "assembly" if mode else None
        if mode and (axis or angle):
            choice = f"assembly:{axis}:{angle}"
        opts = request.get("options", choices.get(choice))
        projector = None
        if mode:
            from .drawing_views import DrawingProjector
            with lock:
                if recent_axial_projector is None or recent_axial_projector[0] != identifier:
                    recent_axial_projector = identifier, DrawingProjector(receipt)
                projector = recent_axial_projector[1]
        meta,out=drawing(receipt,folder,group=group,node=node,
                         section=request.get("section",False),section_mode=mode,section_axis=axis,
                         section_angle=angle,options=opts,projector=projector)
        if route == "/api/inspection":
            from .inspection import inspect_sheet
            state, record = inspect_sheet(meta, out, request, endpoint=endpoint, model=model)
            prefix = "/artifacts/"+record.relative_to(output_dir).as_posix()+"/"
            return {**state, "svg": prefix+"balloon.svg", "dxf": prefix+"balloon.dxf",
                    "csv": prefix+"report.csv", "xlsx": prefix+"report.xlsx", "json": prefix+"record.json"}
        if choice is not None and request.get("remember") is True:
            with lock:
                choices = read_choices()
                choices[choice] = meta["options"]
                tmp = choices_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(choices, ensure_ascii=False), encoding="utf8")
                tmp.replace(choices_path)
        base="/artifacts/"+out.relative_to(output_dir).as_posix()+"/sheet."
        return {**meta,"dxf":base+"dxf","svg":base+"svg",
                "review_url":"/artifacts/"+(out/"drafting.json").relative_to(output_dir).as_posix()}

    def schedule_analyses(identifier, result):
        # The response worker publishes each study atomically. Geometry,
        # selection, and fault injection never wait for a time-history solve.
        dyn=result.get("dynamics") or {}
        pending=[n for n,r in (dyn.get("analyses") or {}).items() if r.get("status")=="pending"]
        if not pending:
            return
        folder=(output_dir/identifier/"dynamics").resolve()
        if folder.parent.parent!=output_dir or not folder.is_dir():
            return
        path=folder/"dynamic-report.json"
        def work():
            from .automatic_runs import run_analyses
            report=json.loads(path.read_bytes())
            def ready(name,record):
                report["analyses"][name]=record
                dest=path.with_suffix(".tmp")
                dest.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
                dest.replace(path)
                fresh=public_dynamics(folder.parent)
                with lock:
                    if identifier in jobs:
                        previous=jobs[identifier]["result"]
                        jobs[identifier]["result"]={**previous,"dynamics":fresh}
            run_analyses(result,folder/"dynamic-model.npz",folder,on_ready=ready,requested=pending)
        with lock:
            if identifier not in analysis_tasks:
                analysis_tasks[identifier]=analysis_pool.submit(work)

    def run(identifier, function, signature=None):
        update(identifier, status="running")
        try:
            started = time.monotonic()
            receipt = function(lambda message: update(identifier, message=message))
            first = public_result(receipt)
            if {"step","glb","bom"} <= first["files"].keys():
                update(identifier, result=first, model_ready=True, preview=None,
                       geometry_seconds=round(time.monotonic()-started,3))
            failure = build_dynamics(identifier, receipt)
            result = public_result(receipt)
            if failure:
                result["dynamics"] = failure
            message = "已完成实体与有限元动力学模型" if (result["dynamics"] or {}).get("status") == "complete" else "已完成实体校验和导出"
            update(identifier, status="complete", message=message, result=result, preview=None,
                   total_seconds=round(time.monotonic()-started,3))
            schedule_analyses(identifier,result)
            if (signature and result["files"].get("glb") and
                    (result.get("dynamics") or {}).get("status") == "complete" and
                    not (result.get("metrics") or {}).get("depth_unresolved")):
                with lock:
                    recent_inputs[signature]=identifier
        except Exception as error:
            update(identifier, status="failed", message=str(error))

    class StudioServer(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 64

        def server_close(self):
            super().server_close()
            executor.shutdown(wait=False, cancel_futures=True)
            pack_executor.shutdown(wait=False, cancel_futures=True)
            analysis_pool.shutdown(wait=False, cancel_futures=True)
            fe_workspace.close()
            blade_workspace.close()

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
            length = target.stat().st_size
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix == ".svg":
                content_type = "image/svg+xml"
            if target.suffix == ".js":
                content_type = "text/javascript; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                with target.open("rb") as stream:
                    shutil.copyfileobj(stream,self.wfile,1024*1024)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                pass

        def send_shaft_response(self, identifier, job, analysis):
            result = job.get("result", {})
            dynamics = result.get("dynamics") or {}
            if dynamics.get("model_type") != "shaft-beam" or dynamics.get("status") != "complete":
                self.respond(422, {"error": "当前任务没有可用于启停分析的轴系有限元模型。"})
                return
            machine = result.get("machine")
            family = machine.get("family") if isinstance(machine, dict) else None
            if not isinstance(family, str):
                family = None
            job_dir = output_dir / identifier
            try:
                matrix = (job_dir / "dynamics" / "dynamic-model.npz").resolve()
                if not matrix.is_relative_to(job_dir):
                    raise OSError("Matrix is outside the modeling job")
                record = (dynamics.get("analyses") or {}).get(analysis)
                if record and record.get("status")=="pending":
                    schedule_analyses(identifier,result)
                    task=analysis_tasks.get(identifier)
                    if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
                        self.respond(422,{"error":"后台工况计算未完成，请检查模型和本机计算记录。"})
                        return
                    self.respond(202,{"status":"pending","message":"正在计算工况"})
                    return
                saved = matrix.with_name(analysis+".json")
                if record and record.get("status") == "failed":
                    self.respond(422, {"error":record["message"]})
                    return
                if record and saved.is_file():
                    data = json.loads(saved.read_bytes())
                    digest = hashlib.sha256(matrix.read_bytes()).hexdigest()
                    if data.get("source_model_sha256") != digest or record.get("source_model_sha256") != digest:
                        raise ValueError("轴系矩阵与已保存结果不匹配，请重新导入。")
                    probes = matrix.with_name("transient-probes.npz")
                    if analysis == "transient" and probes.is_file():
                        data["files"] = {"probes_npz":"/artifacts/" + probes.relative_to(output_dir).as_posix()}
                elif analysis == "studies":
                    from .rotor_studies import solve_rotor_studies
                    data = solve_rotor_studies(matrix, result.get("spec"), machine_family=family)
                elif analysis == "transient":
                    from .sketch_transient import solve_transient
                    probes = matrix.with_name("transient-probes.npz")
                    data = solve_transient(matrix, result.get("spec"), probe_file=probes, machine_family=family)
                    if probes.is_file():
                        data = {**data, "files": {**data.get("files", {}),
                            "probes_npz": "/artifacts/" + probes.relative_to(output_dir).as_posix()}}
                else:
                    from .sketch_runup import solve_runup
                    data = solve_runup(matrix, result.get("spec"), machine_family=family)
            except ValueError as error:
                self.respond(422, {"error": str(error)})
                return
            except (OSError, BadZipFile, KeyError, TypeError, ImportError):
                self.respond(422, {"error": "无法读取或求解此任务的轴系响应。"})
                return
            self.respond(200, data)

        def do_GET(self):
            if not self.safe_host():
                self.respond(403, {"error": "Local host required"})
                return
            path = urlparse(self.path).path
            if path in {"/", "/index.html"}:
                self.send_file(static, "index.html")
                with lock:
                    if not warmup:
                        warmup.append(executor.submit(warm_geometry))
            elif path in {"/rotor", "/rotor/"}:
                self.send_file(static, "rotor.html")
            elif path in {"/test-runs", "/test-runs/"}:
                self.send_file(static, "test-run.html")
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
            elif path.startswith("/api/rotors/"):
                result = blade_workspace.get(path)
                self.respond(*(result or (404, {"error": "Unknown rotor-design route"})))
            elif path.startswith("/api/fe/"):
                result = fe_workspace.get(path)
                self.respond(*(result or (404, {"error": "Unknown matrix-response route"})))
            elif path == "/api/machines":
                from .rotating_machines import MACHINE_FAMILIES
                from .civil_turbofan import FAMILY, TITLE
                self.respond(200, {"families": {**MACHINE_FAMILIES, FAMILY: TITLE}})
            elif path == "/api/jobs":
                with lock:
                    self.respond(200, {"jobs": [{key: value for key, value in job.items() if key not in {"result","preview"}}
                                                for job in sorted(jobs.values(), key=lambda item: item["created"], reverse=True)]})
            elif path == "/api/skills":
                from .skillpack import list_engine_skills
                self.respond(200,{"skills":list_engine_skills(),"weights_updated":False})
            elif path == "/api/test-bench/replay":
                if not (output_dir / "test-bench/replay.json").is_file():
                    self.respond(404, {"error": "本机尚无可回放的实测台次。"})
                    return
                self.send_file(output_dir, "test-bench/replay.json")
            elif path.startswith("/api/jobs/"):
                identifier, separator, subroute = path.removeprefix("/api/jobs/").partition("/")
                with lock:
                    job = jobs.get(identifier)
                    job = job.copy() if job else None
                if not job or (separator and subroute not in {"runup", "transient", "studies"}):
                    self.respond(404, {"error": "Unknown job"})
                elif separator:
                    self.send_shaft_response(identifier, job, subroute)
                else:
                    if job["status"]=="complete":
                        schedule_analyses(identifier,job["result"])
                    # Lightweight polls after the client has mounted the GLB.
                    if urlparse(self.path).query=="brief" and job["status"]=="running":
                        job.pop("result",None)
                        job.pop("preview",None)
                    self.respond(200, job)
            else:
                self.respond(404, {"error": "Unknown route"})

        def body(self, maximum=15 * 1024 * 1024):
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ValueError("Use application/json.")
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > maximum:
                raise ValueError(f"Request must be no larger than {maximum // 1024**2} MB.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Request body must be a JSON object.")
            return body

        def discard_rejected_body(self):
            # Closing a Windows TCP socket with unread POST bytes may reset it
            # before the client receives our response. Drain only bounded requests,
            # with a short timeout; no rejected body is parsed or persisted.
            previous_timeout = self.connection.gettimeout()
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 24 * 1024**2:
                    return
                deadline = time.monotonic() + 2
                while size and time.monotonic() < deadline:
                    self.connection.settimeout(min(1, max(.01, deadline-time.monotonic())))
                    chunk = self.rfile.read(min(size, 65536))
                    if not chunk:
                        break
                    size -= len(chunk)
            except (ValueError, OSError):
                pass
            finally:
                self.connection.settimeout(previous_timeout)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self.safe_host() or (origin and urlparse(origin).netloc != self.headers.get("Host")):
                self.discard_rejected_body()
                self.respond(403, {"error": "Same-origin local requests only"})
                return
            path = urlparse(self.path).path
            if path == "/api/faults":
                try:
                    body=self.body(maximum=4096)
                    identifier=body.pop("job",None)
                    with lock:
                        job=jobs.get(identifier) if isinstance(identifier,str) else None
                    if not job or job.get("status")!="complete" or set(body)-{"fault","rpm","severity","shaft"}:
                        raise ValueError("请先选取已计算的轴系模型和有效的故障参数。")
                    result=job["result"]
                    dyn=result.get("dynamics") or {}
                    if dyn.get("model_type")!="shaft-beam" or dyn.get("status")!="complete":
                        raise ValueError("此模型没有可用于故障注入的轴系梁单元。")
                    folder=(output_dir/identifier).resolve()
                    matrix=(folder/"dynamics"/"dynamic-model.npz").resolve()
                    if folder.parent!=output_dir or not matrix.is_relative_to(folder) or not matrix.is_file():
                        raise ValueError("未找到有效的轴系矩阵。")
                    family=(result.get("machine") or {}).get("family")
                    from .fault_injection import solve_fault
                    started=time.perf_counter()
                    with fault_lock:
                        case=solve_fault(matrix,result.get("spec") or {},machine_family=family,**body)
                    for entry in (dyn.get("analyses") or {}).values():
                        digest=entry.get("source_model_sha256") if isinstance(entry,dict) else None
                        if digest and case["source_model_sha256"]!=digest:
                            raise ValueError("矩阵与当前分析版本不匹配，请重新计算后再注入。")
                    case["compute_ms"]=round(1000*(time.perf_counter()-started),2)
                    self.respond(200,case)
                except (ValueError,TypeError,KeyError,OSError,OverflowError) as exc:
                    self.respond(400,{"error":str(exc)})
                except Exception:
                    self.respond(500,{"error":"稳态故障计算未收敛，请降低程度或调整转速后重试。"})
                return
            if path in {"/api/drawings", "/api/inspection", "/api/drawing-pack", "/api/drawing-inventory", "/api/drawing-selection"}:
                try:
                    limit = {"/api/inspection": 128*1024, "/api/drawing-selection": 1024*1024}.get(path, 16*1024)
                    body=self.body(maximum=limit)
                    identifier=body.get("job")
                    with lock:
                        job=jobs.get(identifier) if isinstance(identifier,str) else None
                        ready = job and (job.get("status") == "complete" or job.get("model_ready") is True)
                        result = job.get("result") if ready else None
                    if not result or not isinstance(result.get("files"), dict):
                        raise ValueError("请先完成三维建模")
                    sheet=render_drawing(identifier,result,body,path)
                    self.respond(200,sheet)
                except (ValueError,KeyError,TypeError,OSError) as exc:
                    self.respond(400,{"error":str(exc)})
                except Exception as exc:
                    self.respond(500,{"error":"工程图生成失败，"+str(exc)})
                return
            if path.startswith("/api/rotors/"):
                try:
                    result=blade_workspace.post(path,self.body(maximum=128*1024))
                    self.respond(*(result or (404, {"error":"Unknown rotor-design route"})))
                except (ValueError,TypeError,KeyError,OSError) as error:
                    self.respond(400,{"error":str(error)})
                return
            if path.startswith("/api/fe/"):
                try:
                    result = fe_workspace.post(path, self.body(maximum=24 * 1024**2))
                    self.respond(*(result or (404, {"error": "Unknown matrix-response route"})))
                except (ValueError, TypeError, KeyError, OSError) as error:
                    self.respond(400, {"error": str(error)})
                return
            if path not in {"/api/machines", "/api/rebuild-radial", "/api/jobs", "/api/rebuild", "/api/rebuild-concept", "/api/rebuild-profile", "/api/rebuild-shaft", "/api/reanalyze-rotor"}:
                self.respond(404, {"error": "Unknown route"})
                return
            try:
                with lock:
                    model_busy = any(job["status"] in {"queued", "running"} for job in jobs.values())
                if model_busy:
                    self.discard_rejected_body()
                    self.respond(409, {"error": "已有建模任务正在运行，请完成后再提交。"})
                    return
                body = self.body()
                identifier = uuid4().hex
                job_dir = output_dir / identifier
                signature=None
                if path == "/api/machines":
                    from .machine_sketch import build_machine_template
                    from .rotating_machines import MACHINE_FAMILIES
                    family = body.get("family")
                    from .civil_turbofan import FAMILY
                    if not isinstance(family,str) or (family not in MACHINE_FAMILIES and family != FAMILY) or set(body)!={"family"}:
                        raise ValueError("请选择机型库中的一种设备。")
                    function = lambda progress: build_machine_template(family, job_dir, progress=progress)
                elif path == "/api/jobs":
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
                    workflow=body.get('workflow','auto')
                    detailed=body.get("detailed",False)
                    bare_shaft=body.get("bare_shaft",False)
                    if not isinstance(bare_shaft,bool) or not isinstance(detailed,bool) or not isinstance(workflow,str):
                        raise ValueError("无效的识别选项。")
                    if workflow in {"auto","shaft_dxf"} and not detailed and isinstance(body.get("family",""),str):
                        signature=(hashlib.sha256(data).digest(),workflow,prompt,body.get("family"),model,bare_shaft)
                        with lock:
                            prior=jobs.get(recent_inputs.get(signature))
                        if prior:
                            required=[prior["result"]["files"].get(k) for k in ("glb","bom","step")]
                            required.append(prior["result"]["dynamics"]["files"].get("model_npz"))
                            if all(href and (output_dir/href.removeprefix("/artifacts/")).is_file() for href in required):
                                self.respond(202,{"id":prior["id"],"status":"complete","reused":True})
                                return
                    if workflow == "shaft_dxf":
                        from .shaft_dxf import build_shaft_dxf
                        if b"SECTION" not in data[:4096] or b"\0" in data:
                            raise ValueError("请选择文本格式的轴系 DXF。")
                        job_dir.mkdir()
                        drawing = job_dir / "source.dxf"
                        drawing.write_bytes(data)
                        function = lambda progress: build_shaft_dxf(drawing, job_dir, progress=progress, bare_shaft=bare_shaft)
                    else:
                        family = body.get("family")
                        from .rotating_machines import MACHINE_FAMILIES
                        if family is not None and (not isinstance(family,str) or family not in MACHINE_FAMILIES or workflow!="auto"):
                            raise ValueError("请选择有效的旋转机械类型。")
                        if workflow not in {'auto','engine','axial','cad','profile'}:
                            raise ValueError('Unsupported sketch workflow')
                        from .fast_sketch import normalize_upload
                        normalized=normalize_upload(data)
                        job_dir.mkdir()
                        image_path = job_dir / "uploaded-sketch"
                        if normalized is not data:
                            (job_dir/"original-upload").write_bytes(data)
                        image_path.write_bytes(normalized)
                        def preview(draft):
                            # Only a view until recognition selects the final assembly.
                            result=public_result(draft)
                            if result["files"].get("glb"):
                                update(identifier,preview={"glb":result["files"]["glb"],"spec":draft.get("spec"),
                                                           "type":draft.get("preview_type"),
                                                           "machine":{k:draft["machine"][k] for k in ("reference_view","components","family_label")
                                                                      if k in (draft.get("machine") or {})}})
                        options=dict(interactive=True, family=family, detailed=detailed, bare_shaft=bare_shaft,
                                     on_preview=preview) if workflow=="auto" else {}
                        function = lambda progress: build_sketch(image_path, prompt, job_dir, progress=progress,
                            endpoint=endpoint, model=model,workflow=workflow, **options)
                elif path == "/api/rebuild-radial":
                    parent_id=body.get("parent_job")
                    diameter=body.get("outer_diameter_mm")
                    if not isinstance(parent_id,str) or type(diameter) not in (int,float) or not 5<=diameter<=10000:
                        raise ValueError("请指定 5 到 10000 mm 的外径")
                    with lock:
                        parent=jobs.get(parent_id) or {}
                    profile=(((parent.get("result") or {}).get("machine") or {}).get("radial_profile"))
                    parent_dir=(output_dir/parent_id).resolve()
                    original=(parent_dir/"uploaded-sketch").resolve()
                    if (parent.get("status")!="complete" or not profile or parent_dir.parent!=output_dir
                            or original.parent!=parent_dir or not original.is_file()):
                        raise ValueError("未找到可校准的正视轮廓")
                    job_dir.mkdir()
                    def function(progress):
                        from .radial_profile import build_radial_sketch
                        source=job_dir/"uploaded-sketch"
                        source.write_bytes(original.read_bytes())
                        receipt=build_radial_sketch(source,job_dir,profile=profile,outer_diameter_mm=diameter,progress=progress)
                        receipt["parent_job"]=parent_id
                        (job_dir/"sketch-receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,allow_nan=False),encoding="utf8")
                        return receipt
                elif path in {"/api/rebuild-shaft", "/api/reanalyze-rotor"}:
                    parent_id = body.get("parent_job")
                    if not isinstance(parent_id,str):
                        raise ValueError("请选择已有轴系。")
                    with lock:
                        parent = jobs.get(parent_id) or {}
                        previous = parent.get("result") or {}
                    parent_dir = (output_dir/parent_id).resolve()
                    if (parent.get("status") != "complete" or parent_dir.parent != output_dir or
                            (previous.get("dynamics") or {}).get("model_type") != "shaft-beam"):
                        raise ValueError("没有可重算的轴系模型。")
                    if path == "/api/rebuild-shaft":
                        length = body.get("length_mm")
                        if (type(length) not in (int,float) or not 1 <= length <= 20000 or
                            (previous.get("machine") or {}).get("radial_profile") or
                            (previous.get("machine") or {}).get("scale_status") not in ("specified-length","nominal-unscaled")):
                            raise ValueError("请指定有效的全长。")
                        original = (parent_dir/"uploaded-sketch").resolve()
                        if not original.is_file() or original.parent != parent_dir:
                            raise ValueError("未找到原始草图。")
                    job_dir.mkdir()
                    def function(progress):
                        receipt_path = job_dir/"sketch-receipt.json"
                        if path == "/api/rebuild-shaft":
                            from .shaft_profile import build_shaft_sketch
                            source = job_dir/"uploaded-sketch"
                            source.write_bytes(original.read_bytes())
                            receipt = build_shaft_sketch(source, job_dir, overall_length_mm=length, progress=progress,
                                                         bare_shaft=bool(previous["machine"].get("bare_shaft")))
                        else:
                            # Create a distinct calculation record. Old CAD and old
                            # analysis files remain unchanged and are never replaced.
                            progress("正在读取已验证的装配与惯量")
                            files = {}
                            for key, href in previous["files"].items():
                                if key == "receipt":
                                    continue
                                target = (output_dir/href.removeprefix("/artifacts/")).resolve()
                                if target.is_file() and target.is_relative_to(output_dir):
                                    files[key] = str(target)
                            if not {"step","bom","glb"}.issubset(files):
                                raise ValueError("历史装配缺少分件或几何数据。")
                            expected = previous["dynamics"].get("source_step_sha256")
                            if expected and hashlib.sha256(Path(files["step"]).read_bytes()).hexdigest() != expected:
                                raise ValueError("历史 STEP 与原建模记录不匹配。")
                            receipt = {k:v for k,v in previous.items() if k not in {"dynamics","files"}}
                            receipt.update(status="complete", files=files, receipt=str(receipt_path))
                        receipt["parent_job"] = parent_id
                        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, allow_nan=False),encoding="utf-8")
                        return receipt
                elif path == "/api/rebuild-profile":
                    from .hand_workflow import profile_dimensions, rebuild_hand_profile
                    width, thickness = profile_dimensions(body.get("width_mm"), body.get("thickness_mm"))
                    parent_job = body.get("parent_job")
                    if not isinstance(parent_job, str):
                        raise ValueError("缺少二维草图的建模任务。")
                    with lock:
                        parent = jobs.get(parent_job, {})
                        if parent.get("status") != "complete" or not parent.get("result", {}).get("hand_profile"):
                            raise ValueError("没有找到可重建的二维草图。")
                    parent_dir = (output_dir / parent_job).resolve()
                    if not parent_dir.is_relative_to(output_dir):
                        raise ValueError("二维草图目录超出工作台范围。")
                    job_dir.mkdir()
                    function = lambda progress: rebuild_hand_profile(parent_dir, job_dir, width_mm=width,
                                                                      thickness_mm=thickness, progress=progress)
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
                        from .engine_support import read_paths
                        expansion = expand_concept_recipe(recipe)
                        files = (export_concept_recipe(recipe, job_dir / "model", profile=inherited_profile)
                                 if inherited_profile is not None else export_concept_recipe(recipe, job_dir / "model"))
                        receipt_path = job_dir / "sketch-receipt.json"
                        receipt = {
                            "status": "complete", "workflow": "axial_assembly", "recipe": recipe,
                            "load_paths": read_paths(files),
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
                        files = export_cad(spec, job_dir / "model", part_steps=True)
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
                    if len(jobs) >= 64:
                        expired=next(iter(jobs))
                        jobs.pop(expired)
                        analysis_tasks.pop(expired,None)
                        for key,value in list(recent_inputs.items()):
                            if value==expired:
                                del recent_inputs[key]
                    jobs[identifier] = job
                    executor.submit(run, identifier, function, signature)
                self.respond(202, {"id": identifier, "status": "queued"})
            except (ValueError, TypeError, KeyError) as error:
                self.respond(400, {"error": str(error)})

    return StudioServer(("127.0.0.1", port), Handler)


def serve_studio(output_dir, port=8768, *, endpoint=None, model=DEFAULT_MODEL):
    with create_studio(output_dir, port, endpoint=endpoint, model=model) as server:
        print(f"3D Make Studio: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
