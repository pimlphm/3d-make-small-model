"""Geometric invariants, atomic export, and executable reward checks."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from gymnasium.utils.env_checker import check_env
import numpy as np
import trimesh

from make3d.env import SceneConstructionEnv, action_for_object, scene_matches, score_scene
from make3d.scene import build_scene, export_scene, validate_scene


TASKS_PATH = Path(__file__).resolve().parents[1] / "data" / "tasks.jsonl"
TASKS = [json.loads(line) for line in TASKS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
BOX = TASKS[0]["target_scene"]


class SceneTests(unittest.TestCase):
    def test_input_is_copied_and_unusable_values_are_rejected(self):
        source = deepcopy(BOX)
        normalized = validate_scene(source)
        normalized["objects"][0]["position"][0] = 1
        self.assertEqual(source["objects"][0]["position"][0], 0)
        malformed = []
        for field, value in [
            ("position", [float("nan"), 0, 0]),
            ("position", [False, 0, 0]),
            ("position", [11, 0, 0]),
            ("scale", [0, 1, 1]),
            ("color", [1, 0, 0]),
            ("color", [1, 0, 0, float("inf")]),
            ("name", "../escape"),
            ("type", "python"),
        ]:
            candidate = deepcopy(BOX)
            candidate["objects"][0][field] = value
            malformed.append(candidate)
        malformed.extend([
            {"objects": deepcopy(BOX["objects"]) * 2},
            {"objects": deepcopy(BOX["objects"]) * 33},
            {"objects": [], "execute": "anything"},
        ])
        for candidate in malformed:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                validate_scene(candidate)

    def test_real_mesh_bounds_and_volume(self):
        scene = deepcopy(BOX)
        scene["objects"][0].update(position=[1, 2, 3], scale=[2, 3, 4])
        mesh_scene = build_scene(scene)
        np.testing.assert_allclose(mesh_scene.bounds, [[0, 0.5, 1], [2, 3.5, 5]])
        self.assertAlmostEqual(sum(mesh.volume for mesh in mesh_scene.geometry.values()), 24)

    def test_exports_are_complete_reusable_and_concurrent(self):
        with tempfile.TemporaryDirectory() as folder:
            with ThreadPoolExecutor(max_workers=2) as pool:
                exports = list(pool.map(lambda _: export_scene(BOX, folder), range(2)))
            self.assertEqual(exports[0], exports[1])
            saved = exports[0]
            self.assertEqual(json.loads(Path(saved["scene_json"]).read_text()), validate_scene(BOX))
            loaded = trimesh.load(saved["glb"], force="scene")
            self.assertEqual(len(loaded.geometry), 1)
            np.testing.assert_allclose(loaded.bounds, [[-0.5] * 3, [0.5] * 3])
            self.assertFalse(any(path.name.startswith(".scene-") for path in Path(folder).iterdir()))

    def test_failed_validation_leaves_no_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                export_scene({"objects": []}, folder)
            with self.assertRaises(ValueError):
                export_scene(BOX, folder, "../escape")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_transparent_material_is_encoded_in_glb(self):
        with tempfile.TemporaryDirectory() as folder:
            exported = export_scene(TASKS[-1]["target_scene"], folder)
            raw = Path(exported["glb"]).read_bytes()
            json_length = int.from_bytes(raw[12:16], "little")
            container = json.loads(raw[20:20 + json_length])
            materials = container["materials"]
            self.assertTrue(any(mat.get("alphaMode") == "BLEND" for mat in materials))
            self.assertTrue(any(mat.get("alphaMode") == "OPAQUE" for mat in materials))

    def test_incomplete_existing_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            exported = export_scene(BOX, folder)
            Path(exported["glb"]).write_bytes(b"broken")
            with self.assertRaises(ValueError):
                export_scene(BOX, folder)


class EnvironmentTests(unittest.TestCase):
    def test_standard_gymnasium_contract(self):
        check_env(SceneConstructionEnv(TASKS), skip_render_check=True)

    def test_every_authored_task_has_a_successful_rollout(self):
        env = SceneConstructionEnv(TASKS)
        for index, task in enumerate(TASKS):
            observation, info = env.reset(seed=42, options={"task_index": index})
            self.assertTrue(env.observation_space.contains(observation))
            self.assertEqual(info["score"], 0)
            for obj in task["target_scene"]["objects"]:
                observation, reward, terminated, truncated, info = env.step(action_for_object(obj))
                self.assertGreater(reward, 0)
                self.assertFalse(truncated)
                self.assertTrue(env.observation_space.contains(observation))
            self.assertTrue(terminated)
            self.assertTrue(info["success"])
            self.assertAlmostEqual(info["score"], 1, delta=1e-6)

    def test_invalid_action_preserves_scene_and_step_limit_truncates(self):
        env = SceneConstructionEnv(TASKS, max_steps=2)
        env.reset(seed=7, options={"task_index": 3})
        action = action_for_object(TASKS[3]["target_scene"]["objects"][0], "remove")
        _, reward, terminated, truncated, info = env.step(action)
        self.assertLess(reward, 0)
        self.assertEqual(info["scene"], {"objects": []})
        self.assertFalse(terminated)
        self.assertFalse(truncated)
        _, reward, terminated, truncated, info = env.step(action)
        self.assertTrue(truncated)
        self.assertFalse(terminated)
        with self.assertRaises(RuntimeError):
            env.step(action)

    def test_edit_actions_improve_geometry_and_extras_reduce_reward(self):
        task = TASKS[3]
        env = SceneConstructionEnv([task], max_steps=10)
        env.reset(seed=3)
        obj = deepcopy(task["target_scene"]["objects"][0])
        obj.update(position=[-2, 0, 0.5], scale=[0.5, 0.5, 0.5], color=[0, 1, 0, 1])
        env.step(action_for_object(obj))
        translate = action_for_object(obj, "translate")
        translate["position"] = np.array([1, 0, 0], dtype=np.float32)
        _, reward, _, _, _ = env.step(translate)
        self.assertGreater(reward, 0)
        target = task["target_scene"]["objects"][0]
        _, reward, _, _, _ = env.step(action_for_object(target, "scale"))
        self.assertGreater(reward, 0)
        _, reward, _, _, _ = env.step(action_for_object(target, "color"))
        self.assertGreater(reward, 0)
        _, _, terminated, _, info = env.step(action_for_object(task["target_scene"]["objects"][1]))
        self.assertTrue(terminated)
        self.assertTrue(scene_matches(info["scene"], task["target_scene"]))
        extra = deepcopy(task["target_scene"])
        extra_obj = deepcopy(target)
        extra_obj["name"] = "object_31"
        extra["objects"].append(extra_obj)
        self.assertLess(score_scene(extra, task["target_scene"]), 1)


if __name__ == "__main__":
    unittest.main()
