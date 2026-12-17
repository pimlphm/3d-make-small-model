"""Execute and persist independent analyses while the FE matrices are still local."""
import hashlib
import json
import logging


def run_analyses(receipt, model_path, output, *, on_ready=None, requested=None):
    results = {}
    digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
    family = (receipt.get("machine") or {}).get("family")
    spec = receipt.get("spec")
    for name, label in (("studies","转子特性"), ("runup","简支扫频"), ("transient","启停时程")):
        if requested is not None and name not in requested:
            continue
        try:
            if name == "studies":
                from .rotor_studies import solve_rotor_studies, rotor_studies_csv
                data = solve_rotor_studies(model_path, spec, machine_family=family)
                (output/"studies.csv").write_text(rotor_studies_csv(data), encoding="utf-8-sig", newline="")
            elif name == "runup":
                from .sketch_runup import solve_runup
                data = solve_runup(model_path, spec, machine_family=family)
            else:
                from .sketch_transient import solve_transient
                data = solve_transient(model_path, spec, probe_file=output/"transient-probes.npz", machine_family=family)
            if data.get("status") != "complete" or data.get("source_model_sha256",digest) != digest:
                raise ValueError("计算结果与当前模型不一致。")
            dest = output/f"{name}.json"
            temp = dest.with_suffix(".tmp")
            temp.write_text(json.dumps({**data, "source_model_sha256":digest}, ensure_ascii=False,
                                       allow_nan=False, separators=(",",":")),encoding="utf-8")
            temp.replace(dest)
            results[name] = {"status":"complete", "summary":data["summary"], "source_model_sha256":digest}
        except Exception as exc:
            # One failed study must not hide accepted geometry or another result.
            logging.exception("Failed %s analysis", name)
            results[name] = {"status":"failed","message": str(exc) if isinstance(exc,ValueError) else label+"未完成，请查看计算记录。"}
        if on_ready:
            on_ready(name,results[name])
    return results
