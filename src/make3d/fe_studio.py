"""Small Studio API boundary for the independent matrix-response workspace."""
from concurrent.futures import ThreadPoolExecutor
import base64
import io
import json
from pathlib import Path
from threading import RLock
import time
from uuid import uuid4

from .fe_response import (import_matrix_upload, run_response_worker,
                          validate_conditions, _sha, _write_json)


class FEWorkspace:
    def __init__(self, output_root):
        self.root = Path(output_root).resolve()
        self.folder = self.root / "fe"
        self.models, self.jobs = {}, {}
        self.lock = RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make3d-fe")
        for manifest in self.folder.glob("models/*/matrix-manifest.json"):
            try:
                value = json.loads(manifest.read_text(encoding="utf-8"))
                value["id"] = manifest.parent.name
                self.models[value["id"]] = value
            except (ValueError, OSError):
                continue
        for receipt_path in self.folder.glob("jobs/*/fe-receipt.json"):
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                identifier = receipt_path.parent.name
                self.jobs[identifier] = {"id": identifier, "status": "complete", "created": receipt_path.stat().st_mtime,
                    "message": "已加载本地矩阵响应结果", "result": self.public_result(receipt, receipt_path.parent)}
            except (ValueError, OSError, KeyError):
                continue

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def public_result(self, receipt, job_folder):
        files = {}
        for key, value in receipt["files"].items():
            # All response artifacts are immediate children of this job. Rebase
            # old absolute paths after migration, then verify recorded content.
            path = job_folder / Path(value).name
            if not path.is_file() or not path.resolve().is_relative_to(self.root):
                raise ValueError("矩阵响应产物缺失或越过结果目录。")
            if receipt.get("file_sha256", {}).get(key) != _sha(path):
                raise ValueError("矩阵响应产物哈希不一致。")
            files[key] = "/artifacts/" + path.relative_to(self.root).as_posix()
        return {"summary": receipt["summary"], "chart": receipt["chart"], "files": files,
                "scope": "imported-matrix-response", "cad_to_fe_verified": False, "engineering_verified": False}

    def get(self, path):
        with self.lock:
            if path == "/api/fe/models":
                return 200, {"models": list(self.models.values()), "scope": "imported-reviewed-matrices"}
            if path == "/api/fe/jobs":
                return 200, {"jobs": [{key: value for key, value in job.items() if key != "result"}
                                      for job in sorted(self.jobs.values(), key=lambda job: job["created"], reverse=True)]}
            for prefix, items in [("/api/fe/models/", self.models), ("/api/fe/jobs/", self.jobs)]:
                if path.startswith(prefix):
                    value = items.get(path[len(prefix):])
                    return (200, value) if value else (404, {"error": "未找到此矩阵或响应任务。"})
        return None

    def add_model(self, payload):
        identifier = uuid4().hex
        manifest = import_matrix_upload(payload, self.folder / "models" / identifier)
        with self.lock:
            self.models[identifier] = manifest
        return 201, manifest

    def demo(self):
        import numpy as np
        buffer = io.BytesIO()
        np.savez_compressed(buffer, M=np.diag([2., 3.]), K=np.diag([200., 1200.]),
                            C=np.diag([.2, .3]), G_R1=np.array([[0., .08], [-.08, 0.]]))
        return self.add_model({"matrix_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
            "filename": "independent_2dof_verification.npz", "reviewed": True, "si_units_confirmed": True,
            "dof_units": "translation", "source_description": "独立编写的 2 DOF 线性数值验证例；不是当前概念模型或航空发动机的有限元矩阵。"})

    def post(self, path, payload):
        if path == "/api/fe/models":
            return self.add_model(payload)
        if path == "/api/fe/demo":
            return self.demo()
        if path != "/api/fe/jobs":
            return None
        with self.lock:
            if any(job["status"] in {"queued", "running"} for job in self.jobs.values()):
                return 409, {"error": "已有矩阵响应任务在计算，请完成后再提交。"}
            model_id = payload.get("model_id")
            if not isinstance(model_id, str) or model_id not in self.models:
                raise ValueError("请先导入并选择一个已审核矩阵。")
            manifest = self.models[model_id]
            conditions = validate_conditions(payload, manifest)
            identifier = uuid4().hex
            job_folder = self.folder / "jobs" / identifier
            job_folder.mkdir(parents=True, exist_ok=False)
            matrix = self.folder / "models" / model_id / "reviewed-matrices.npz"
            request = {"matrix_path": str(matrix), "manifest": manifest, "conditions": conditions}
            request_path = job_folder / "request.json"
            _write_json(request_path, request)
            self.jobs[identifier] = {"id": identifier, "status": "queued", "created": time.time(),
                "model_id": model_id, "message": "已接收矩阵与工况，等待数值预检"}
            self.executor.submit(self._run, identifier, request_path, job_folder)
        return 202, {"id": identifier, "status": "queued"}

    def _run(self, identifier, request_path, folder):
        with self.lock:
            self.jobs[identifier].update(status="running", message="正在隔离进程中检查矩阵并计算全阶响应")
        try:
            receipt = run_response_worker(request_path, folder)
            result = self.public_result(receipt, folder)
            with self.lock:
                self.jobs[identifier].update(status="complete", message="响应与全阶残差已保存；工程验收仍需单独完成", result=result)
        except Exception as error:
            with self.lock:
                self.jobs[identifier].update(status="failed", message=str(error))
