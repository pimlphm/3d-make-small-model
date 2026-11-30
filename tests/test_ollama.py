import io
import json
from unittest.mock import MagicMock, patch

import pytest

from make3d.ollama import generate_scene


SCENE = {"objects": [{"name": "object_0", "type": "box", "position": [0, 0, 0],
                       "scale": [1, 1, 1], "color": [1, 0, 0, 1]}]}


def reply_stream(content, reason="stop"):
    return io.StringIO(json.dumps({"done": True, "done_reason": reason, "model": "make3d:9b-q4",
                                   "message": {"content": json.dumps(content)}}))


def test_teacher_plan_is_model_output_and_request_uses_matching_schema():
    opener = MagicMock()
    opener.open.return_value = reply_stream({"scene": SCENE, "plan": ["Create a unit red box at the origin."]})
    with patch("make3d.ollama.build_opener", return_value=opener):
        scene, metrics = generate_scene("Make a box", with_plan=True)
    request = json.loads(opener.open.call_args.args[0].data)
    assert request["format"]["required"] == ["scene", "plan"]
    assert scene == SCENE
    assert metrics["construction_plan"] == ["Create a unit red box at the origin."]


def test_truncated_scene_is_rejected():
    opener = MagicMock()
    opener.open.return_value = reply_stream(SCENE, reason="length")
    with patch("make3d.ollama.build_opener", return_value=opener), pytest.raises(RuntimeError):
        generate_scene("Make a box")


def test_invalid_teacher_plan_is_rejected():
    opener = MagicMock()
    opener.open.return_value = reply_stream({"scene": SCENE, "plan": [""]})
    with patch("make3d.ollama.build_opener", return_value=opener), pytest.raises(ValueError):
        generate_scene("Make a box", with_plan=True)
