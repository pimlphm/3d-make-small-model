"""Audited-matrix response adapter, isolated from concept CAD and model inference.

All matrix loading disables pickle. Archive/header budgets are checked before
arrays are allocated. The response calculation runs on imported matrices.
The recorded SHA-256 identifies the implementation used for each run.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

MAX_UPLOAD_BYTES = 16 * 1024**2
MAX_EXPANDED_BYTES = 128 * 1024**2
MAX_ARRAY_BYTES = 256 * 1024**2
MAX_DOF = 512
MAX_POINTS = 20001
MAX_WORKER_SECONDS = 120


def _finite(value, label, low=-1e12, high=1e12):
    if isinstance(value, bool):
        raise ValueError(f"{label}需要填写有限数字。")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{label}需要填写有限数字。") from error
    if not math.isfinite(result) or not low <= result <= high:
        raise ValueError(f"{label}需要在 {low:g}～{high:g} 范围内。")
    return result


def _integer(value, label, low, high):
    number = _finite(value, label, low, high)
    if not number.is_integer():
        raise ValueError(f"{label}需要是整数。")
    return int(number)


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _key(keys, name, required=False):
    for key in (name, name.lower(), name + "_full", name + "_constrained"):
        if key in keys:
            return key
    if required:
        raise ValueError(f"矩阵文件缺少 {name}。")
    return None


def preflight_npz(path):
    """Inspect every selected matrix's NPY header before allocating its array."""
    import numpy as np
    path = Path(path)
    if not path.is_file() or path.suffix.lower() != ".npz" or not 0 < path.stat().st_size <= MAX_UPLOAD_BYTES:
        raise ValueError("请上传不超过 16 MiB 的已审核矩阵 NPZ 文件。")
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > 128 or len(set(names)) != len(names):
                raise ValueError("矩阵压缩包包含过多或重复条目。")
            if any("/" in name or "\\" in name or not name.endswith(".npy") for name in names):
                raise ValueError("矩阵压缩包仅接受顶层 NPY 数据项。")
            if sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
                raise ValueError("矩阵解压后超过 128 MiB；请使用已消除约束的计算矩阵。")
            keys = {name[:-4] for name in names}
            selected = {name: _key(keys, name, required=name in {"M", "K"}) for name in ("M", "K", "C")}
            rotor_keys = sorted((key for key in keys if re.fullmatch(r"G_R\d+", key)), key=lambda key: int(key[3:]))
            gyro = rotor_keys or ([_key(keys, "G")] if _key(keys, "G") else [])
            if not gyro and "G_source" in keys:
                raise ValueError("G_source 尚未转换为规范符号；请审核符号后保存为 G 或 G_Rn。")
            headers = {}
            for key in [key for key in selected.values() if key] + gyro:
                with archive.open(key + ".npy") as stream:
                    version = np.lib.format.read_magic(stream)
                    if version == (1, 0):
                        shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                    elif version in {(2, 0), (3, 0)}:
                        shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                    else:
                        raise ValueError("不支持的矩阵 NPY 格式。")
                if dtype.hasobject or dtype.kind not in "fiu":
                    raise ValueError(f"{key} 必须为实数数值数组，禁止对象与复数矩阵。")
                if len(shape) not in (2, 3) or any(size < 1 for size in shape):
                    raise ValueError(f"{key} 形状不合法。")
                if math.prod(shape) * dtype.itemsize > MAX_EXPANDED_BYTES:
                    raise ValueError("矩阵头声明的数组超过内存预算。")
                headers[key] = {"shape": list(shape), "dtype": str(dtype)}
            mshape = headers[selected["M"]]["shape"]
            if len(mshape) != 2 or mshape[0] != mshape[1] or not 1 <= mshape[0] <= MAX_DOF:
                raise ValueError(f"M 必须为 1～{MAX_DOF} 阶方阵；不能靠截取或丢弃自由度降低规模。")
            n = mshape[0]
            for key in [key for key in selected.values() if key] + gyro:
                shape = headers[key]["shape"]
                valid_shape = shape == [n, n] or (key == _key(keys, "G") and len(shape) == 3 and shape[1:] == [n, n] and shape[0] <= 16)
                if not valid_shape:
                    raise ValueError(f"{key} 必须与 M 的自由度维数匹配。")
            if len(gyro) > 16:
                raise ValueError("交互预算最多支持 16 个转子 G 矩阵。")
    except (zipfile.BadZipFile, EOFError) as error:
        raise ValueError("无法读取 NPZ 矩阵压缩包。") from error
    return {"dof_count": n, "matrix_keys": selected, "gyro_keys": gyro,
            "rotor_ids": [key[2:] for key in rotor_keys], "headers": headers,
            "source_sha256": _sha(path), "archive_bytes": path.stat().st_size,
            "expanded_bytes": sum(entry.file_size for entry in entries)}


def parse_rpm(value):
    text = str(value).strip().replace("，", ",")
    if "=" not in text:
        return _finite(text, "带符号转速 rpm", -1e6, 1e6) * 2 * math.pi / 60
    result = {}
    for entry in text.split(","):
        pair = entry.split("=")
        if len(pair) != 2 or not re.fullmatch(r"R\d+", pair[0].strip(), re.I):
            raise ValueError("逐转子转速请使用 R1=3000,R2=-5000，单位 rpm。")
        key = pair[0].strip().upper()
        if key in result:
            raise ValueError("逐转子转速包含重复编号。")
        result[key] = _finite(pair[1], key + " 转速 rpm", -1e6, 1e6) * 2 * math.pi / 60
    return result


def load_reviewed_model(path, rpm="0"):
    """Load a matrix system and report its numerical preflight checks."""
    import numpy as np
    from . import matrix_response as solver
    inspection = preflight_npz(path)
    speeds = parse_rpm(rpm)
    with np.load(path, allow_pickle=False) as data:
        arrays = {name: np.asarray(data[key], dtype=np.float64) if key else None
                  for name, key in inspection["matrix_keys"].items()}
        gyros = [np.asarray(data[key], dtype=np.float64) for key in inspection["gyro_keys"]]
        if len(gyros) == 1 and gyros[0].ndim == 3:
            gyros = list(gyros[0])
        if isinstance(speeds, dict):
            if not inspection["rotor_ids"] or set(speeds) != set(inspection["rotor_ids"]):
                raise ValueError("必须为文件中的每个 G_Rn 指定且仅指定一个带符号转速。")
            speed_values = [speeds[key] for key in inspection["rotor_ids"]]
        else:
            speed_values = [speeds] * len(gyros) if gyros else speeds
        if not gyros and speeds != 0:
            raise ValueError("矩阵没有 G；不能在此输入非零转速并声称包含陀螺效应。")
        for name, array in list(arrays.items()) + [(f"G_{i}", g) for i, g in enumerate(gyros)]:
            if array is not None and not np.isfinite(array).all():
                raise ValueError(f"{name} 包含 NaN 或无穷值。")
        skew_errors = []
        for gyro in gyros:
            error = float(np.linalg.norm(gyro + gyro.T) / max(np.linalg.norm(gyro), np.finfo(float).tiny))
            if error > 1e-8:
                raise ValueError("G 未通过反对称性检查，请核实矩阵约定与陀螺项符号。")
            skew_errors.append(error)
        model = solver.LinearRotor(arrays["M"], arrays["K"], arrays["C"],
                                   gyros=gyros, speeds=speed_values if gyros else ())
        def symmetry(a):
            return float(np.linalg.norm(a-a.T) / max(np.linalg.norm(a), np.finfo(float).tiny))
        inspection["numerical_precheck"] = {"mass_symmetric_positive_definite": True,
            "mass_symmetry_relative_error": symmetry(model.M),
            "stiffness_symmetry_relative_error": symmetry(model.K),
            "damping_symmetry_relative_error": symmetry(model.C), "gyro_skew_relative_errors": skew_errors}
        inspection["speeds_rad_s"] = speed_values
    return model, inspection


def import_matrix_upload(payload, folder):
    """Import an explicitly reviewed SI matrix; no CAD job linkage is fabricated."""
    if payload.get("reviewed") is not True or payload.get("si_units_confirmed") is not True:
        raise ValueError("请确认矩阵已审核，并已按自由度映射采用 SI 单位。")
    description = payload.get("source_description", "")
    units = payload.get("dof_units")
    if not isinstance(description, str) or not 3 <= len(description.strip()) <= 500:
        raise ValueError("请填写矩阵来源及审核依据（3～500 字）。")
    if units not in {"translation", "rotation", "mixed"}:
        raise ValueError("请选择自由度单位：平动、转动或混合。")
    encoded = payload.get("matrix_base64")
    if not isinstance(encoded, str) or len(encoded) > MAX_UPLOAD_BYTES * 4 // 3 + 4:
        raise ValueError("矩阵文件不得超过 16 MiB。")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("矩阵文件编码无效。") from error
    if not 0 < len(data) <= MAX_UPLOAD_BYTES:
        raise ValueError("矩阵文件为空或超过 16 MiB。")
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    matrix = folder / "reviewed-matrices.npz"
    matrix.write_bytes(data)
    # This preflight does not import or allocate a complete linear system in HTTP.
    inspection = preflight_npz(matrix)
    manifest = {"id": folder.name, "source_description": description.strip(), "dof_units": units,
        "user_declared_reviewed": True, "user_declared_si_units": True,
        "source_filename": Path(str(payload.get("filename", "M_K_G_C.npz"))).name[:120],
        "inspection": inspection, "cad_to_fe_verified": False, "engineering_verified": False}
    _write_json(folder / "matrix-manifest.json", manifest)
    return manifest


def validate_conditions(payload, manifest):
    n = manifest["inspection"]["dof_count"]
    method = payload.get("method", "newmark")
    if method not in {"newmark", "auto"}:
        raise ValueError("当前支持 Python Newmark-β 或小矩阵指数传播。")
    if method == "auto" and n > 128:
        raise ValueError("指数传播的交互预算为 128 DOF；该矩阵请显式选择 Newmark-β。")
    points = _integer(payload.get("points", 2001), "输出点数", 2, MAX_POINTS)
    if points * n * 8 * 12 > MAX_ARRAY_BYTES:
        raise ValueError("响应工作数组超过 256 MiB，请减少输出点数。")
    duration = _finite(payload.get("duration_s", .1), "时长 s", 1e-6, 3600)
    frequency = _finite(payload.get("frequency_hz", 10), "激励频率 Hz", 0, 1e5)
    if frequency * duration / (points-1) > 1/12:
        raise ValueError("每个载荷周期至少需要 12 个输出间隔，请增加点数或缩短时长。")
    rpm = str(payload.get("rpm", "0"))
    parse_rpm(rpm)
    return {"rpm": rpm, "amplitude": _finite(payload.get("amplitude", 1), "广义载荷幅值"),
        "frequency_hz": frequency, "load_dof": _integer(payload.get("load_dof", 0), "施加载荷 DOF", 0, n-1),
        "observe_dof": _integer(payload.get("observe_dof", 0), "观测 DOF", 0, n-1),
        "duration_s": duration, "points": points, "method": method}


def solve_reviewed_response(matrix_path, manifest, conditions, output_dir):
    """Compute response + full-order balance residual and persist auditable outputs."""
    import numpy as np
    from . import matrix_response as solver
    conditions = validate_conditions(conditions, manifest)
    model, inspection = load_reviewed_model(matrix_path, conditions["rpm"])
    if inspection["source_sha256"] != manifest["inspection"]["source_sha256"]:
        raise ValueError("矩阵与导入时哈希不一致，请重新导入审核。")
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0, conditions["duration_s"], conditions["points"])
    force = np.zeros(model.n)
    force[conditions["load_dof"]] = conditions["amplitude"]
    solver_digest = _sha(solver.__file__)
    result = solver.harmonic_response(model, t, force, 2 * math.pi * conditions["frequency_hz"],
                                      method=conditions["method"])
    if not all(np.isfinite(a).all() for a in (result.q, result.v, result.a)):
        raise ValueError("响应出现非有限值，请检查稳定性、矩阵与工况。")
    residual = result.residual
    residual_max = float(np.max(residual))
    if not math.isfinite(residual_max):
        raise ValueError("全阶平衡残差无效，未发布本次响应。")
    np.savez_compressed(output / "matrix-response.npz", t=t, q=result.q, v=result.v, a=result.a,
                        residual=residual, method=result.method, solver_source_sha256=solver_digest,
                        full_order_balance_residual_max=residual_max)
    observe = conditions["observe_dof"]
    indices = np.unique(np.linspace(0, len(t)-1, min(len(t), 1600), dtype=int))
    chart = {"t": t[indices].tolist(), "q": result.q[indices, observe].tolist(),
        "v": result.v[indices, observe].tolist(), "a": result.a[indices, observe].tolist(),
        "residual": residual[indices].tolist(), "dof_units": manifest["dof_units"], "observe_dof": observe}
    _write_json(output / "chart.json", chart)
    with (output / "selected-dof.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s", "generalized_displacement", "generalized_velocity", "generalized_acceleration", "normalized_balance_residual"])
        writer.writerows(zip(t, result.q[:, observe], result.v[:, observe], result.a[:, observe], residual))
    warnings = []
    if inspection["matrix_keys"]["C"] is None:
        warnings.append("文件未提供 C，本次显式采用零结构阻尼。")
    if not inspection["gyro_keys"]:
        warnings.append("文件未提供 G，本次不包含陀螺项。")
    # A residual is not a time-resolution study. Report the highest undamped
    # natural frequency when a symmetric generalized eigenproblem is applicable.
    fmax = None
    if inspection["numerical_precheck"]["stiffness_symmetry_relative_error"] < 1e-10:
        from scipy.linalg import eigh
        eigenvalues = eigh(model.K, model.M, eigvals_only=True, check_finite=False)
        if eigenvalues.min() < -max(abs(eigenvalues).max(), 1) * 1e-10:
            warnings.append("K 存在负广义特征值，请审核静态稳定性；有限响应不证明模型稳定。")
        fmax = float(np.sqrt(max(0, eigenvalues.max())) / (2 * math.pi))
        if fmax * (t[1]-t[0]) > .05:
            warnings.append("输出间隔不足以用每周期 20 点解析最高未阻尼频率；需进行时间步收敛核验。")
    else:
        warnings.append("K 非对称，未用对称特征问题估算最高固有频率。")
    summary = {"analysis": "reviewed-matrix-rotor-response", "scope": "已导入矩阵的线性响应，独立于当前概念 STEP",
        "source_description": manifest["source_description"], "matrix_sha256": inspection["source_sha256"],
        "solver_source_sha256": solver_digest, "dof_count": model.n, "conditions": conditions,
        "initial_conditions": "q(0)=0, qd(0)=0", "force": "F cos(2*pi*frequency_hz*t)",
        "equation": "M qdd + (C + sum(Omega_r G_r)) qd + K q = f", "speeds_rad_s": inspection["speeds_rad_s"],
        "method": result.method, "preparation_s": result.preparation_s, "solve_s": result.solve_s,
        "residual_max": residual_max, "numerical_pass": residual_max <= 1e-7,
        "undamped_frequency_max_hz": fmax, "numerical_precheck": inspection["numerical_precheck"],
        "response_peak_abs": float(np.max(abs(result.q[:, observe]))), "warnings": warnings,
        "dof_units": manifest["dof_units"], "user_declared_reviewed": True,
        "physics_verified": False, "engineering_verified": False, "cad_to_fe_verified": False,
        "residual_scope": "全阶方程平衡一致性；不能替代时间步收敛、物理验证或工程验收。"}
    _write_json(output / "response-summary.json", summary)
    report = ["# 已审核矩阵响应报告", "", summary["scope"], "", f"矩阵来源：{manifest['source_description']}",
        f"矩阵 SHA-256：`{summary['matrix_sha256']}`", f"求解核 SHA-256：`{solver_digest}`", "",
        f"自由度：{model.n}；方法：{result.method}；载荷 DOF：{conditions['load_dof']}；观测 DOF：{observe}。",
        f"转速输入（rpm）：{conditions['rpm']}；激励：{conditions['frequency_hz']:g} Hz；广义载荷：{conditions['amplitude']:g}。",
        "rpm 和 Hz 分别转换为 rad/s；零初位移、零初速度。广义平动/转动单位依赖用户确认的 DOF 映射。", "",
        f"最大归一化全阶平衡残差：{residual_max:.6g}；数值残差门：{'通过' if summary['numerical_pass'] else '未通过'}。",
        f"准备 {result.preparation_s:.4f} s；求解 {result.solve_s:.4f} s。", "",
        "## 适用范围", "", summary["residual_scope"],
        "当前概念 STEP 未经材料、真实尺度、角色、支承和 DOF 映射审核并组装为此矩阵；不能声称同输入 CAD→FE 已贯通。",
        "矩阵的已审核状态及 SI 单位由导入者声明，本工具不独立认证该声明。",
        "物理验证：未通过验收流程；工程验证：未通过验收流程。", "", "## 提醒", ""]
    report += ["- " + warning for warning in warnings] or ["- 仍需按实际工程问题审核时间步、材料、约束、激励与适用域。"]
    (output / "response-report.md").write_text("\n".join(report), encoding="utf-8")
    files = {"response_npz": str(output / "matrix-response.npz"), "summary_json": str(output / "response-summary.json"),
             "report_md": str(output / "response-report.md"), "selected_csv": str(output / "selected-dof.csv"),
             "chart_json": str(output / "chart.json")}
    receipt = {"status": "complete", "summary": summary, "chart": chart, "files": files,
               "file_sha256": {key: _sha(path) for key, path in files.items()}}
    _write_json(output / "fe-receipt.json", receipt)
    return receipt


def run_response_worker(request_path, output_dir):
    """Bound native numerical work to an isolated, hidden subprocess and timeout."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({key: "2" for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")})
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-B", "-m", "make3d.fe_response", "run", str(request_path), str(output)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=MAX_WORKER_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"矩阵响应超过 {MAX_WORKER_SECONDS} 秒预算；请缩短时长、减少点数或使用经验证的降阶矩阵。") from error
    (output / "worker.log").write_text(result.stdout, encoding="utf-8")
    (output / "worker-error.log").write_text(result.stderr, encoding="utf-8")
    if result.returncode:
        error_path = output / "fe-error.json"
        message = json.loads(error_path.read_text(encoding="utf-8")).get("error") if error_path.exists() else "隔离响应进程未完成，请查看本地 worker-error.log。"
        raise ValueError(message)
    return json.loads((output / "fe-receipt.json").read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run"])
    parser.add_argument("request")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        request = json.loads(Path(args.request).read_text(encoding="utf-8"))
        solve_reviewed_response(request["matrix_path"], request["manifest"], request["conditions"], args.output)
    except Exception as error:
        Path(args.output).mkdir(parents=True, exist_ok=True)
        _write_json(Path(args.output) / "fe-error.json", {"error": str(error), "status": "failed"})
        raise SystemExit(1)


if __name__ == "__main__":
    main()
