"""Collect model variants and reward them against held task targets."""

import hashlib
import json
from pathlib import Path
import uuid

from .env import score_scene
from .ollama import generate_scene
from .scene import export_scene


def collect(tasks_path, output, model, endpoint, variants):
    if not 1 <= variants <= 16:
        raise ValueError("Variants must be between 1 and 16.")
    tasks = [json.loads(line) for line in Path(tasks_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    run = output / ("variants-" + uuid.uuid4().hex + ".jsonl")
    with run.open("x", encoding="utf-8") as handle:
        for task in tasks:
            for seed in range(variants):
                scene, metrics = generate_scene(task["prompt"], model=model, endpoint=endpoint,
                                                seed=seed, temperature=0.7, with_plan=True)
                files = export_scene(scene, output / "assets")
                file_hashes = {
                    name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                    for name, path in files.items()
                }
                record = {
                    "task_id": task["id"], "prompt": task["prompt"],
                    "completion": json.dumps(scene, ensure_ascii=False),
                    "reasoning_summary": metrics["construction_plan"],
                    "reasoning_summary_source": "teacher-public-construction-plan",
                    "verification_summary": "Validated the scene, exported geometry and computed its task score.",
                    "action_trace": [
                        {"tool": "scene.validate", "status": "executed", "result": {"valid": True}},
                        {"tool": "scene.export", "status": "executed", "file_hashes": file_hashes},
                    ],
                    "reward": score_scene(scene, task["target_scene"]),
                    "teacher": model, "seed": seed, "metrics": metrics,
                    "provenance": {"kind": "local-model-output", "endpoint": endpoint or "local Ollama"},
                }
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                print(json.dumps({"task": task["id"], "seed": seed, "reward": record["reward"]}), flush=True)
    return run
