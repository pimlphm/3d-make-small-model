"""Train scene-JSON policies with supervised learning or verified GRPO rewards."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid


PACKAGES = ("torch", "transformers", "trl", "peft", "accelerate", "datasets", "bitsandbytes")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def within_root(root: Path, value: str | Path) -> Path:
    path = Path(value).expanduser()
    path = (path if path.is_absolute() else root / path).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path must be within the project root: {path}")
    return path


def configure_storage(root: Path) -> None:
    """Set caches before any ML imports so downloads and temporary files stay local."""
    locations = {
        "HF_HOME": "cache/huggingface",
        "HF_HUB_CACHE": "cache/huggingface/hub",
        "HF_XET_CACHE": "cache/huggingface/xet",
        "HF_ASSETS_CACHE": "cache/huggingface/assets",
        "HF_DATASETS_CACHE": "cache/huggingface/datasets",
        "TORCH_HOME": "cache/torch",
        "TORCH_EXTENSIONS_DIR": "cache/torch-extensions",
        "TORCHINDUCTOR_CACHE_DIR": "cache/torch-inductor",
        "TRITON_CACHE_DIR": "cache/triton",
        "NUMBA_CACHE_DIR": "cache/numba",
        "CUDA_CACHE_PATH": "cache/cuda",
        "XDG_CACHE_HOME": "cache",
        "WANDB_DIR": "logs/wandb",
        "TEMP": "tmp/training",
        "TMP": "tmp/training",
        "TMPDIR": "tmp/training",
    }
    for name, relative in locations.items():
        directory = within_root(root, relative)
        directory.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(directory)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.dont_write_bytecode = True
    tempfile.tempdir = os.environ["TMPDIR"]


def messages(value: object, label: str) -> list[dict]:
    if isinstance(value, str) and value.strip():
        role = "assistant" if label == "completion" else "user"
        return [{"role": role, "content": value}]
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label} must be nonempty text or a message list")
    result = []
    for message in value:
        if not isinstance(message, dict) or message.get("role") not in {"system", "user", "assistant", "tool"}:
            raise ValueError(f"Invalid role in {label}")
        if not isinstance(message.get("content"), str) or not message["content"].strip():
            raise ValueError(f"Only nonempty text messages are supported in {label}")
        result.append(dict(message))
    return result


def read_dataset(path: Path, mode: str, include_plan: bool = False) -> list[dict]:
    from .ollama import SYSTEM_PROMPT
    from .scene import validate_scene

    if include_plan and mode != "sft":
        raise ValueError("Public construction plans can be included in SFT data.")
    rows = []
    with path.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("A sample must be an object")
                if "messages" in row:
                    conversation = messages(row["messages"], "messages")
                    if mode == "sft":
                        if len(conversation) < 2 or conversation[-1]["role"] != "assistant":
                            raise ValueError("SFT messages must end with an assistant response")
                        row["prompt"], row["completion"] = conversation[:-1], conversation[-1:]
                    else:
                        if conversation[-1]["role"] != "user":
                            raise ValueError("GRPO messages must end with the user's task")
                        row["prompt"] = conversation
                else:
                    row["prompt"] = messages(row.get("prompt"), "prompt")
                    if mode == "sft":
                        row["completion"] = messages(row.get("completion"), "completion")
                if row["prompt"][-1]["role"] not in {"user", "tool"}:
                    raise ValueError("The prompt must end before an assistant response")
                if not any(message["role"] == "system" for message in row["prompt"]):
                    row["prompt"].insert(0, {"role": "system", "content": SYSTEM_PROMPT})
                if mode == "sft" and any(item["role"] != "assistant" for item in row["completion"]):
                    raise ValueError("Completion messages must have assistant roles")
                if include_plan:
                    if len(row["completion"]) != 1:
                        raise ValueError("Plan SFT requires one assistant scene response per sample")
                    plan = row.get("reasoning_summary")
                    if isinstance(plan, str):
                        plan = [plan]
                    if not isinstance(plan, list) or not 1 <= len(plan) <= 5 or any(
                        not isinstance(step, str) or not step.strip() or len(step) > 200 for step in plan
                    ):
                        raise ValueError("A public construction plan needs 1 to 5 nonempty steps of at most 200 characters")
                    scene = validate_scene(json.loads(row["completion"][0]["content"]))
                    row["completion"][0]["content"] = json.dumps(
                        {"scene": scene, "plan": plan}, ensure_ascii=False
                    )
                    system = next(message for message in row["prompt"] if message["role"] == "system")
                    system["content"] += (
                        " Wrap the result in {scene: ..., plan: [...]} and provide a brief, "
                        "public construction plan describing object placement and dimensions."
                    )
                if "target_scene" in row:
                    row["target_scene"] = validate_scene(row["target_scene"])
                elif mode == "grpo":
                    raise ValueError("GRPO samples need a target_scene for verified rewards")
                rows.append(row)
            except (ValueError, TypeError) as error:
                raise ValueError(f"Dataset line {line_number}: {error}") from error
    if not rows:
        raise ValueError("Dataset has no samples")
    return rows


def resolve_checkpoint(model: str, root: Path) -> str:
    candidate = Path(model)
    local = candidate if candidate.is_absolute() else root / candidate
    if local.exists():
        return str(within_root(root, local))
    return model


def checkpoint_issues(model: str, root: Path) -> list[str]:
    if "gguf" in model.lower() or (":" in model and not Path(model).exists()):
        return ["Use a trainable Hugging Face checkpoint directory or repository ID. The inference model alias or GGUF cannot be used here."]
    path = Path(model)
    if path.exists():
        path = within_root(root, path)
        if not path.is_dir() or not (path / "config.json").is_file():
            return ["A local checkpoint directory needs config.json and saved model weights."]
        if not list(path.glob("*.safetensors")) and not list(path.glob("pytorch_model*.bin")):
            return ["No safetensors or PyTorch model weights found in the checkpoint directory."]
        return []
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", model):
        return ["The checkpoint directory does not exist and the model is not an organization/repository ID."]
    return []


def readiness(model: str, root: Path, row_count: int, mode: str) -> dict:
    issues = checkpoint_issues(model, root)
    versions = {}
    for package in PACKAGES:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
            issues.append(f"Install missing training package {package}")
    gpu = {"available": False}
    if versions["torch"]:
        try:
            import torch

            if torch.cuda.is_available():
                properties = torch.cuda.get_device_properties(0)
                gpu = {
                    "available": True,
                    "name": properties.name,
                    "total_gib": round(properties.total_memory / 1024**3, 2),
                    "compute_capability": list(torch.cuda.get_device_capability(0)),
                    "torch_cuda": torch.version.cuda,
                }
                if gpu["compute_capability"][0] < 6:
                    issues.append("The NF4 training configuration requires CUDA compute capability 6.0 or newer.")
            else:
                issues.append("CUDA is unavailable. Install a compatible CUDA PyTorch build and NVIDIA driver.")
        except Exception as error:
            issues.append(f"CUDA readiness check failed: {error}")
    return {
        "status": "readiness",
        "ready_to_attempt": not issues,
        "mode": mode,
        "model": model,
        "samples": row_count,
        "packages": versions,
        "gpu": gpu,
        "issues": issues,
        "memory_fit": "Full 9B training has not been verified on an 8 GB GPU. This check does not establish that model loading or backpropagation fits.",
        "weights_updated": False,
    }


def scene_reward(completions: list, target_scene: list, **kwargs) -> list[float]:
    """Score completed scene JSON using the same validator and target metrics as the environment."""
    from .env import score_scene
    from .scene import validate_scene

    if len(completions) != len(target_scene):
        raise ValueError("Completion and target batch lengths differ")
    rewards = []
    for completion, target in zip(completions, target_scene):
        try:
            text = completion if isinstance(completion, str) else completion[-1]["content"]
            scene = validate_scene(json.loads(text))
            rewards.append(float(score_scene(scene, target)))
        except (ValueError, TypeError, KeyError, IndexError):
            rewards.append(0.0)
    return rewards


def train(args, config: dict, root: Path, rows: list[dict], report: dict) -> Path:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, prepare_model_for_kbit_training
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import GRPOConfig, GRPOTrainer, SFTConfig, SFTTrainer

    model_id = resolve_checkpoint(args.model or config["base_model"], root)
    revision = config.get("revision")
    output_base = within_root(root, args.output or config["output_dir"])
    run_id = args.mode + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    output = output_base / run_id
    output.mkdir(parents=True, exist_ok=False)
    receipt = {
        **report, "status": "running", "run_id": run_id, "configuration": config,
        "overrides": {"max_steps": args.max_steps, "resume_from_checkpoint": args.resume_from_checkpoint},
    }
    receipt_path = output / "training-receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        # This tiny operation checks that the installed CUDA binaries support the actual GPU.
        (torch.ones(1, device="cuda") + 1).item()
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        load_options = {"cache_dir": os.environ["HF_HUB_CACHE"], "revision": revision, "trust_remote_code": False}
        hf_config = AutoConfig.from_pretrained(model_id, **load_options)
        loader = AutoModelForCausalLM
        if hf_config.model_type in {"qwen3_5", "qwen3_5_text"}:
            from transformers import Qwen3_5ForCausalLM

            loader = Qwen3_5ForCausalLM
        quantization = None
        if config.get("load_in_4bit", True):
            quantization = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=dtype,
            )
        model = loader.from_pretrained(
            model_id, **load_options, dtype=dtype, device_map={"": 0},
            quantization_config=quantization, attn_implementation="sdpa",
        )
        if quantization is not None:
            model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
        model.config.use_cache = False
        tokenizer = AutoTokenizer.from_pretrained(model_id, **load_options)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        tokenizer.padding_side = "left" if args.mode == "grpo" else "right"
        lora = LoraConfig(task_type="CAUSAL_LM", target_modules="all-linear", **config["lora"])
        settings = dict(config[args.mode])
        if args.max_steps is not None:
            settings["max_steps"] = args.max_steps
        common = {
            "output_dir": str(output), "logging_dir": str(output / "logs"),
            "seed": config.get("seed", 42), "gradient_checkpointing": True,
            "bf16": dtype == torch.bfloat16, "fp16": dtype == torch.float16,
            "report_to": "none", "push_to_hub": False, "logging_steps": 1,
            "save_steps": 10, "save_total_limit": 2, "dataloader_num_workers": 0,
            "optim": "adamw_torch", **settings,
        }
        if args.mode == "sft":
            dataset = Dataset.from_list([{key: row[key] for key in ("prompt", "completion")} for row in rows])
            training_config = SFTConfig(**common, packing=False, completion_only_loss=True)
            trainer = SFTTrainer(model=model, args=training_config, train_dataset=dataset,
                                 processing_class=tokenizer, peft_config=lora)
        else:
            dataset = Dataset.from_list([{key: row[key] for key in ("prompt", "target_scene")} for row in rows])
            training_config = GRPOConfig(**common, use_vllm=False, remove_unused_columns=False,
                                         generation_kwargs={"do_sample": True})
            trainer = GRPOTrainer(model=model, args=training_config, train_dataset=dataset,
                                  processing_class=tokenizer, peft_config=lora, reward_funcs=scene_reward)
        with (output / "prepared-data.jsonl").open("w", encoding="utf-8") as prepared:
            for row in rows:
                prepared.write(json.dumps(row, ensure_ascii=False) + "\n")
        resume = str(within_root(root, args.resume_from_checkpoint)) if args.resume_from_checkpoint else None
        if resume:
            state = json.loads((Path(resume) / "trainer_state.json").read_text(encoding="utf-8"))
            if settings["max_steps"] <= state["global_step"]:
                raise ValueError("max_steps must exceed the resumed checkpoint's global_step")
        result = trainer.train(resume_from_checkpoint=resume)
        trainer.save_model(str(output / "adapter"))
        tokenizer.save_pretrained(output / "adapter")
        receipt.update(status="trained", weights_updated=True, metrics=result.metrics,
                       base_revision=getattr(hf_config, "_commit_hash", revision), adapter="adapter")
    except Exception as error:
        receipt.update(status="failed", weights_updated=False, error=str(error))
        raise
    finally:
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=os.environ.get("MAKE3D_HOME", REPOSITORY_ROOT))
    parser.add_argument("--config", default=str(REPOSITORY_ROOT / "config/training.json"))
    parser.add_argument("--mode", choices=("sft", "grpo"), default="sft")
    parser.add_argument("--model")
    parser.add_argument("--dataset")
    parser.add_argument("--output")
    parser.add_argument("--max-steps", type=int)
    parser.add_argument("--resume-from-checkpoint")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-plan", action="store_true",
                        help="Include a supplied public construction plan in SFT response JSON.")
    args = parser.parse_args(argv)
    try:
        root = args.project_root.resolve()
        configure_storage(root)
        config = json.loads(within_root(root, args.config).read_text(encoding="utf-8-sig"))
        model = resolve_checkpoint(args.model or config["base_model"], root)
        dataset_source = args.dataset or str(REPOSITORY_ROOT / config[args.mode + "_dataset"])
        dataset_path = within_root(root, dataset_source)
        rows = read_dataset(dataset_path, args.mode, include_plan=args.include_plan)
        report = readiness(model, root, len(rows), args.mode)
        report["include_plan"] = args.include_plan
        report["dataset_sha256"] = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
        report["dataset"] = str(dataset_path.relative_to(root))
        if args.max_steps is not None and args.max_steps <= 0:
            raise ValueError("--max-steps must be positive")
        settings = config[args.mode]
        if args.mode == "grpo":
            effective_batch = settings["per_device_train_batch_size"] * settings["gradient_accumulation_steps"]
            if settings["num_generations"] < 2 or effective_batch % settings["num_generations"]:
                raise ValueError("GRPO needs at least two generations and a divisible effective batch size")
        if args.output:
            within_root(root, args.output)
        if args.dry_run:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if report["issues"]:
            raise ValueError("; ".join(report["issues"]))
        output = train(args, config, root, rows, report)
        print(json.dumps({"status": "trained", "output": str(output), "weights_updated": True}))
        return 0
    except (ValueError, OSError, KeyError, ImportError, RuntimeError) as error:
        print(json.dumps({"status": "blocked", "weights_updated": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
