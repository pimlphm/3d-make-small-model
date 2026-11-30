"""Regression checks for teacher imports, output containment and reward wiring."""

import importlib.util
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from make3d.train import (
    checkpoint_issues,
    configure_storage,
    read_dataset,
    resolve_checkpoint,
    scene_reward,
    within_root,
)


ROOT = Path(os.environ.get("MAKE3D_HOME", Path(__file__).resolve().parents[1])).resolve()
TEST_DIRECTORY = ROOT / "tmp" / "training-tests"
TEST_DIRECTORY.mkdir(parents=True, exist_ok=True)
TARGET = {"objects": [{
    "name": "object_0", "type": "box", "position": [0, 0, 0],
    "scale": [1, 1, 1], "color": [1, 0, 0, 1],
}]}


class TrainingDataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEST_DIRECTORY)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "teacher.jsonl"

    def write_sample(self, sample):
        self.path.write_text(json.dumps(sample) + "\n", encoding="utf-8")

    def test_teacher_metadata_survives_normalization(self):
        self.write_sample({
            "prompt": "Make one red box", "completion": json.dumps(TARGET),
            "reasoning_summary": "Use one box", "action_trace": [{"tool": "scene.replace"}],
            "provenance": {"source_type": "authored_reference"},
        })
        row = read_dataset(self.path, "sft")[0]
        self.assertEqual(row["prompt"][0]["role"], "system")
        self.assertEqual(row["prompt"][-1]["content"], "Make one red box")
        self.assertEqual(json.loads(row["completion"][0]["content"]), TARGET)
        self.assertEqual(row["provenance"]["source_type"], "authored_reference")
        self.assertEqual(row["reasoning_summary"], "Use one box")
        self.assertEqual(row["action_trace"], [{"tool": "scene.replace"}])

    def test_messages_keep_supplied_system_prompt(self):
        self.write_sample({"messages": [
            {"role": "system", "content": "Return scene JSON"},
            {"role": "user", "content": "Make a box"},
            {"role": "assistant", "content": json.dumps(TARGET)},
        ]})
        row = read_dataset(self.path, "sft")[0]
        self.assertEqual(len(row["prompt"]), 2)
        self.assertEqual(row["prompt"][0]["content"], "Return scene JSON")

    def test_sft_can_include_a_public_construction_plan(self):
        plan = ["Place one unit box at the origin.", "Set its RGBA color to opaque red."]
        self.write_sample({
            "prompt": "Make one red box", "completion": json.dumps(TARGET),
            "reasoning_summary": plan,
        })
        row = read_dataset(self.path, "sft", include_plan=True)[0]
        self.assertEqual(json.loads(row["completion"][0]["content"]), {"scene": TARGET, "plan": plan})
        self.assertIn("Wrap the result in {scene:", row["prompt"][0]["content"])
        self.assertEqual(row["reasoning_summary"], plan)

    def test_sft_plan_rejects_empty_steps(self):
        self.write_sample({
            "prompt": "Make one red box", "completion": json.dumps(TARGET),
            "reasoning_summary": [""],
        })
        with self.assertRaisesRegex(ValueError, "public construction plan"):
            read_dataset(self.path, "sft", include_plan=True)

    def test_grpo_target_stays_out_of_prompt(self):
        self.write_sample({"prompt": "Make a box", "target_scene": TARGET})
        row = read_dataset(self.path, "grpo")[0]
        self.assertEqual(row["target_scene"], TARGET)
        self.assertEqual(row["prompt"][-1]["content"], "Make a box")
        self.assertNotIn("target_scene", json.dumps(row["prompt"]))

    def test_sft_rejects_missing_response(self):
        self.write_sample({"prompt": "Make a box"})
        with self.assertRaisesRegex(ValueError, "completion"):
            read_dataset(self.path, "sft")

    def test_grpo_rejects_missing_target(self):
        self.write_sample({"prompt": "Make a box"})
        with self.assertRaisesRegex(ValueError, "target_scene"):
            read_dataset(self.path, "grpo")

    def test_reward_rejects_invalid_or_empty_completions(self):
        completions = [[{"role": "assistant", "content": json.dumps(TARGET)}], "bad JSON", []]
        self.assertEqual(scene_reward(completions, [TARGET] * 3), [1.0, 0.0, 0.0])

    def test_output_and_checkpoint_containment(self):
        self.assertEqual(within_root(self.root, "checkpoints"), self.root / "checkpoints")
        with self.assertRaisesRegex(ValueError, "project root"):
            within_root(self.root, "../outside")
        self.assertTrue(checkpoint_issues("weights.gguf", self.root))
        self.assertTrue(checkpoint_issues("make3d:9b-q4", self.root))
        self.assertFalse(checkpoint_issues("organization/model", self.root))
        local = self.root / "model"
        local.mkdir()
        self.assertEqual(resolve_checkpoint("model", self.root), str(local))


@unittest.skipUnless(importlib.util.find_spec("trl"), "Optional training packages are not installed")
class TrainerApiTests(unittest.TestCase):
    def test_installed_trl_and_peft_accept_used_arguments(self):
        # OpenCascade and the CUDA Torch build can block Windows' DLL loader
        # when imported into one process. Production training already runs in
        # its own interpreter; exercise that same boundary here.
        if os.name == "nt" and os.environ.get("MAKE3D_TRAINER_API_CHILD") != "1":
            environment = dict(os.environ, MAKE3D_TRAINER_API_CHILD="1")
            # The isolated Windows check measured 110 seconds on its first run
            # and 24 seconds warm. Allow native-import startup variance while
            # retaining every trainer API assertion and a finite process bound.
            result = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()),
                 "TrainerApiTests.test_installed_trl_and_peft_accept_used_arguments"],
                env=environment, cwd=ROOT, capture_output=True, text=True, timeout=240,
                encoding="utf-8", errors="replace",
            )
            self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-4000:])
            self.assertIn("trainer-api-checks-ok", result.stdout)
            return
        configure_storage(ROOT)
        from peft import LoraConfig
        from transformers import Qwen3_5ForCausalLM
        from trl import GRPOConfig, GRPOTrainer, SFTConfig, SFTTrainer

        with tempfile.TemporaryDirectory(dir=TEST_DIRECTORY) as output:
            supervised = SFTConfig(
                output_dir=output, use_cpu=True, bf16=False, max_length=256,
                packing=False, completion_only_loss=True, report_to="none",
            )
            reinforcement = GRPOConfig(
                output_dir=output, use_cpu=True, bf16=False, report_to="none",
                per_device_train_batch_size=1, gradient_accumulation_steps=2,
                num_generations=2, max_completion_length=128, use_vllm=False,
                remove_unused_columns=False, generation_kwargs={"do_sample": True},
            )
            adapter = LoraConfig(task_type="CAUSAL_LM", target_modules="all-linear", r=8)
        self.assertEqual(supervised.max_length, 256)
        self.assertEqual(reinforcement.num_generations, 2)
        self.assertEqual(adapter.target_modules, "all-linear")
        self.assertTrue(callable(Qwen3_5ForCausalLM.from_pretrained))
        for trainer in (SFTTrainer, GRPOTrainer):
            parameters = inspect.signature(trainer.__init__).parameters
            self.assertIn("processing_class", parameters)
            self.assertIn("peft_config", parameters)
        if os.environ.get("MAKE3D_TRAINER_API_CHILD") == "1":
            print("trainer-api-checks-ok")


if __name__ == "__main__":
    unittest.main()
