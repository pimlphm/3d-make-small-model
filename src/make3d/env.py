"""An open Gymnasium environment for primitive scene construction and editing."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

import gymnasium as gym
from gymnasium import spaces
import numpy as np

from .scene import MAX_OBJECTS, PRIMITIVES, validate_scene


OPERATIONS = ("add", "remove", "translate", "scale", "color", "finish")


def score_scene(scene: dict, target: dict) -> float:
    """Score named primitive geometry against a target, from zero to one.

    Type contributes 20%, position 40%, size 25%, and RGBA color 15% for each
    matched name. Missing objects contribute zero. Additional objects enlarge
    the denominator, so adding arbitrary geometry cannot improve a perfect scene.
    """
    candidate = validate_scene(scene)
    reference = validate_scene(target)
    expected = {obj["name"]: obj for obj in reference["objects"]}
    actual = {obj["name"]: obj for obj in candidate["objects"]}
    if not expected:
        return 1.0 if not actual else 0.0
    total = 0.0
    for name, goal in expected.items():
        obj = actual.get(name)
        if obj is None:
            continue
        position_error = np.linalg.norm(np.asarray(obj["position"]) - goal["position"])
        scale_error = np.linalg.norm(np.asarray(obj["scale"]) - goal["scale"])
        color_error = np.mean(np.abs(np.asarray(obj["color"]) - goal["color"]))
        total += (
            0.20 * (obj["type"] == goal["type"])
            + 0.40 * np.exp(-position_error / 0.5)
            + 0.25 * np.exp(-scale_error / 0.25)
            + 0.15 * (1 - color_error)
        )
    extras = len(actual.keys() - expected.keys())
    return float(total / (len(expected) + extras))


def scene_matches(scene: dict, target: dict, tolerance: float = 0.001) -> bool:
    """Require all target names, primitive types and parameters to match."""
    actual = {obj["name"]: obj for obj in validate_scene(scene)["objects"]}
    expected = {obj["name"]: obj for obj in validate_scene(target)["objects"]}
    if actual.keys() != expected.keys():
        return False
    return all(
        actual[name]["type"] == goal["type"]
        and all(
            np.allclose(actual[name][field], goal[field], rtol=0, atol=tolerance)
            for field in ("position", "scale", "color")
        )
        for name, goal in expected.items()
    )


def action_for_object(obj: dict, operation: str = "add") -> dict:
    """Construct a Gym action for one target object or an absolute size/color edit.

    Target object names have the form object_0 through object_31. For translate,
    the position field is a displacement vector, supplied by the caller.
    """
    validate_scene({"objects": [obj]})
    if operation not in OPERATIONS:
        raise ValueError(f"Unknown operation {operation}")
    name = obj["name"]
    try:
        slot = int(name.removeprefix("object_"))
    except ValueError as error:
        raise ValueError("Environment object names must be object_0 through object_31") from error
    if name != f"object_{slot}" or not 0 <= slot < MAX_OBJECTS:
        raise ValueError("Environment object names must be object_0 through object_31")
    return {
        "op": OPERATIONS.index(operation),
        "slot": slot,
        "primitive": PRIMITIVES.index(obj["type"]),
        "position": np.asarray(obj["position"], dtype=np.float32),
        "scale": np.asarray(obj["scale"], dtype=np.float32),
        "color": np.asarray(obj["color"], dtype=np.float32),
    }


class SceneConstructionEnv(gym.Env):
    """Construct an observable goal scene using bounded primitive actions.

    The Dict action always contains op, slot, primitive, position, scale, color.
    op is 0 add, 1 remove, 2 translate, 3 set scale, 4 set color, 5 finish.
    Translate uses position as a displacement. Add uses its absolute center.
    Slots map to stable names object_0 through object_31.

    Rewards are the change in geometric target score minus a 0.01 action cost.
    An invalid action gives -0.10 and preserves the scene. Success adds 1.0 and
    ends the episode. Finish ends immediately, with a further -0.25 if incomplete.
    A maximum-step limit truncates unsuccessful episodes. There are no arbitrary
    collision penalties because overlapping shapes can form valid assemblies.
    """

    metadata = {"render_modes": ["ansi"], "render_fps": 1}

    def __init__(
        self,
        tasks: list[dict] | str | Path,
        max_steps: int = 24,
        render_mode: str | None = None,
    ):
        super().__init__()
        if isinstance(tasks, (str, Path)):
            with Path(tasks).open(encoding="utf-8") as handle:
                tasks = [json.loads(line) for line in handle if line.strip()]
        if not isinstance(tasks, list) or not tasks:
            raise ValueError("At least one scene task is required")
        self.tasks = deepcopy(tasks)
        for task in self.tasks:
            if not isinstance(task, dict) or not {"id", "prompt", "target_scene"} <= task.keys():
                raise ValueError("Each task requires id, prompt and target_scene")
            target = validate_scene(task["target_scene"])
            if not target["objects"]:
                raise ValueError("Task targets must contain at least one object")
            for obj in target["objects"]:
                action_for_object(obj)
            task["target_scene"] = target
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1:
            raise ValueError("max_steps must be a positive integer")
        if render_mode not in (None, "ansi"):
            raise ValueError("Only ansi rendering is supported")
        self.max_steps = max_steps
        self.render_mode = render_mode
        self.action_space = spaces.Dict({
            "op": spaces.Discrete(len(OPERATIONS)),
            "slot": spaces.Discrete(MAX_OBJECTS),
            "primitive": spaces.Discrete(len(PRIMITIVES)),
            "position": spaces.Box(-10, 10, shape=(3,), dtype=np.float32),
            "scale": spaces.Box(0.05, 5, shape=(3,), dtype=np.float32),
            "color": spaces.Box(0, 1, shape=(4,), dtype=np.float32),
        })
        self.observation_space = spaces.Dict({
            "scene": spaces.Box(-1, 1, shape=(MAX_OBJECTS, 14), dtype=np.float32),
            "target": spaces.Box(-1, 1, shape=(MAX_OBJECTS, 14), dtype=np.float32),
            "steps_remaining": spaces.Box(0, 1, shape=(1,), dtype=np.float32),
        })
        self.scene = {"objects": []}
        self.task = None
        self.steps = 0
        self.ended = False

    @staticmethod
    def _features(scene: dict) -> np.ndarray:
        features = np.zeros((MAX_OBJECTS, 14), dtype=np.float32)
        for obj in scene["objects"]:
            index = int(obj["name"].removeprefix("object_"))
            row = features[index]
            row[0] = 1
            row[1 + PRIMITIVES.index(obj["type"])] = 1
            row[4:7] = np.asarray(obj["position"]) / 10
            row[7:10] = np.asarray(obj["scale"]) / 5
            row[10:14] = obj["color"]
        return features

    def _observation(self) -> dict:
        return {
            "scene": self._features(self.scene),
            "target": self._features(self.task["target_scene"]),
            "steps_remaining": np.asarray(
                [max(0, self.max_steps - self.steps) / self.max_steps], dtype=np.float32
            ),
        }

    def _info(self, invalid_action: str | None = None) -> dict:
        return {
            "task_id": self.task["id"],
            "prompt": self.task["prompt"],
            "score": score_scene(self.scene, self.task["target_scene"]),
            "success": scene_matches(self.scene, self.task["target_scene"]),
            "scene": deepcopy(self.scene),
            "invalid_action": invalid_action,
        }

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        options = options or {}
        task_index = options.get("task_index")
        if task_index is None:
            task_index = int(self.np_random.integers(len(self.tasks)))
        if isinstance(task_index, bool) or not isinstance(task_index, int) or not 0 <= task_index < len(self.tasks):
            raise ValueError("task_index is outside the task set")
        self.task = deepcopy(self.tasks[task_index])
        self.scene = {"objects": []}
        self.steps = 0
        self.ended = False
        return self._observation(), self._info()

    def _apply(self, action: Any) -> bool:
        if not self.action_space.contains(action):
            raise ValueError("Action does not match the declared Gymnasium space")
        operation = OPERATIONS[int(action["op"])]
        name = f"object_{int(action['slot'])}"
        objects = {obj["name"]: deepcopy(obj) for obj in self.scene["objects"]}
        if operation == "finish":
            return True
        if operation == "add":
            if name in objects:
                raise ValueError(f"Slot {name} already exists")
            objects[name] = {
                "name": name,
                "type": PRIMITIVES[int(action["primitive"])],
                "position": np.asarray(action["position"]).astype(float).tolist(),
                "scale": np.asarray(action["scale"]).astype(float).tolist(),
                "color": np.asarray(action["color"]).astype(float).tolist(),
            }
        else:
            if name not in objects:
                raise ValueError(f"Slot {name} does not exist")
            if operation == "remove":
                del objects[name]
            elif operation == "translate":
                objects[name]["position"] = (
                    np.asarray(objects[name]["position"]) + action["position"]
                ).astype(float).tolist()
            elif operation == "scale":
                objects[name]["scale"] = np.asarray(action["scale"]).astype(float).tolist()
            else:
                objects[name]["color"] = np.asarray(action["color"]).astype(float).tolist()
        updated = validate_scene({"objects": list(objects.values())})
        self.scene = updated
        return False

    def step(self, action):
        if self.task is None or self.ended:
            raise RuntimeError("Call reset before starting or continuing an episode")
        previous_score = score_scene(self.scene, self.task["target_scene"])
        self.steps += 1
        invalid = None
        finished = False
        try:
            finished = self._apply(action)
        except (ValueError, TypeError, KeyError) as error:
            invalid = str(error)
        info = self._info(invalid)
        reward = -0.10 if invalid else info["score"] - previous_score - 0.01
        terminated = info["success"] or finished
        if info["success"]:
            reward += 1.0
        elif finished:
            reward -= 0.25
        truncated = self.steps >= self.max_steps and not terminated
        self.ended = terminated or truncated
        return self._observation(), float(reward), bool(terminated), bool(truncated), info

    def render(self):
        return json.dumps(self.scene, ensure_ascii=False, indent=2)
