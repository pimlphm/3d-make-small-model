import base64
import hashlib
import io
import json
from unittest.mock import patch

import pytest
from PIL import Image

from make3d.sketch import _decode_envelope, _schema, build_sketch, generate_cad, prepare_image, vision_status


def sketch(tmp_path, color="white", size=(100, 60)):
    path = tmp_path / "drawing.png"
    Image.new("RGB", size, color).save(path)
    return path


def cad(size=20):
    return {"name": "SketchConcept", "units": "mm", "assumptions": ["Hidden geometry is inferred."],
            "parts": [{"name": "Block", "operation": "box", "parameters": {"size": [size, 10, 8]},
                       "position": [0, 0, 0], "rotation": [0, 0, 0], "color": [0.4, 0.6, 0.7, 1]}]}


def reply(spec=None):
    return {"done": True, "done_reason": "stop", "model": "make3d:9b-vision", "eval_count": 200,
            "message": {"content": json.dumps({"observed_features": ["A rectangular outline"],
                                                 "interpretation": "A rectangular concept body.", "cad": spec or cad()})}}


VISION = {"capabilities": ["completion", "vision"], "details": {"family": "qwen35"}}


def test_original_image_is_sent_to_the_same_vision_model(tmp_path):
    path = sketch(tmp_path)
    with patch("make3d.sketch._request", side_effect=[VISION, reply()]) as request:
        spec, metrics = generate_cad(path, "Honor this drawing", model="local-custom:9b")
    show, chat = request.call_args_list
    assert show.args[1] == "/api/show" and show.args[2] == {"model": "local-custom:9b"}
    assert chat.args[2]["model"] == "local-custom:9b"
    user = chat.args[2]["messages"][1]
    assert user["content"] == "Honor this drawing" and "drawing.png" not in user["content"]
    encoded_image = base64.b64decode(user["images"][0])
    assert Image.open(io.BytesIO(encoded_image)).size == (100, 60)
    assert metrics["image"]["original_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert metrics["source"] == "local-ollama-image-conditioned"
    assert spec["parts"][0]["parameters"]["size"] == [20, 10, 8]


def test_text_only_alias_is_rejected_before_generating(tmp_path):
    with patch("make3d.sketch._request", return_value={"capabilities": ["completion"]}) as request:
        with pytest.raises(RuntimeError, match="does not advertise vision"):
            generate_cad(sketch(tmp_path))
    assert request.call_count == 1


def test_unsafe_or_remote_endpoints_never_receive_the_image(tmp_path):
    for endpoint in ["https://example.com", "http://127.0.0.1/redirect", "http://user:pass@localhost:11435"]:
        with patch("make3d.sketch._request") as request, pytest.raises(ValueError):
            generate_cad(sketch(tmp_path), endpoint=endpoint)
        request.assert_not_called()


def test_geometry_failure_is_repaired_by_model_with_original_image(tmp_path):
    validations = []

    def build(spec):
        validations.append(spec)
        if len(validations) == 1:
            raise ValueError("The hollow wall is invalid")

    with patch("make3d.sketch._request", side_effect=[VISION, reply(), reply(cad(30))]) as request:
        spec, metrics = generate_cad(sketch(tmp_path), geometry_validator=build)
    messages = request.call_args.args[2]["messages"]
    assert messages[1]["images"] and "hollow wall" in messages[-1]["content"]
    assert spec["parts"][0]["parameters"]["size"][0] == 30
    assert len(metrics["attempts"]) == 2 and "validation_error" in metrics["attempts"][0]
    assert metrics["attempts"][1]["geometry_validated"] is True


def test_invalid_model_output_never_becomes_a_fixed_template(tmp_path):
    invalid = reply(); invalid["message"]["content"] = "{}"
    with patch("make3d.sketch._request", side_effect=[VISION, invalid, invalid]):
        with pytest.raises(RuntimeError, match="did not produce valid CAD") as result:
            generate_cad(sketch(tmp_path))
    assert len(result.value.attempts) == 2


def test_truncation_is_not_accepted_as_completed_cad(tmp_path):
    truncated = reply(); truncated["done_reason"] = "length"
    with patch("make3d.sketch._request", side_effect=[VISION, truncated]):
        with pytest.raises(RuntimeError, match="truncated"):
            generate_cad(sketch(tmp_path), max_attempts=1)


def test_image_validation_and_resize_are_reproducible(tmp_path):
    encoded, metrics = prepare_image(sketch(tmp_path, size=(2400, 1200)))
    assert Image.open(io.BytesIO(base64.b64decode(encoded))).size == (768, 384)
    assert metrics["original_dimensions"] == [2400, 1200]
    invalid = tmp_path / "fake.png"; invalid.write_text("<svg><script>bad()</script></svg>")
    with pytest.raises(ValueError):
        prepare_image(invalid)


def test_build_preserves_input_and_actual_export_evidence(tmp_path):
    source = sketch(tmp_path)

    def export(spec, output):
        output.mkdir(parents=True)
        glb = output / "model.glb"; glb.write_bytes(b"glTF-placeholder-only-in-mocked-test")
        return {"glb": str(glb)}

    with patch("make3d.sketch._request", side_effect=[VISION, reply()]), patch("make3d.cad.export_cad", side_effect=export):
        receipt = build_sketch(source, "Build the drawing", tmp_path / "run", workflow="cad")
    assert (tmp_path / "run/input-sketch.png").read_bytes() == source.read_bytes()
    stored = json.loads((tmp_path / "run/sketch-receipt.json").read_text(encoding="utf-8"))
    assert stored["metrics"]["attempts"][0]["geometry_validated"]
    assert receipt["weights_updated"] is False and receipt["concept_only"] is True


def test_failed_generation_keeps_failure_and_image_evidence(tmp_path):
    with patch("make3d.sketch._request", return_value={"capabilities": ["completion"]}):
        with pytest.raises(RuntimeError):
            build_sketch(sketch(tmp_path), "Build", tmp_path / "run", workflow="cad")
    failure = json.loads((tmp_path / "run/sketch-failure.json").read_text())
    assert failure["status"] == "failed" and (tmp_path / "run/input-sketch.png").is_file()


def test_generation_schema_bounds_profiles_without_mutating_cad_editor_limits():
    from make3d.cad import CAD_SCHEMA, MAX_PARTS
    original = json.dumps(CAD_SCHEMA, sort_keys=True)
    schema = _schema()["properties"]["cad"]
    assert schema["properties"]["parts"]["maxItems"] == 24
    assert schema["properties"]["assumptions"]["maxItems"] == 6
    assert schema["properties"]["assumptions"]["items"]["maxLength"] == 160
    for branch in schema["properties"]["parts"]["items"]["anyOf"]:
        for name, value in branch["properties"]["parameters"]["properties"].items():
            if name in {"profile", "polygon"}:
                assert value["maxItems"] == 8
    assert json.dumps(CAD_SCHEMA, sort_keys=True) == original
    assert CAD_SCHEMA["properties"]["parts"]["maxItems"] == MAX_PARTS == 128


def test_truncated_response_does_not_exhaust_repair_context(tmp_path):
    truncated = reply(); truncated["done_reason"] = "length"
    truncated["message"]["content"] = '[600,100],' * 10_000
    with patch("make3d.sketch._request", side_effect=[VISION, truncated, reply()]) as request:
        _, metrics = generate_cad(sketch(tmp_path))
    retry = request.call_args.args[2]
    assert len(retry["messages"]) == 3 and retry["messages"][1]["images"]
    assert len(retry["messages"][-1]["content"]) < 2500
    assert not any(message["role"] == "assistant" for message in retry["messages"])
    assert retry["options"]["num_predict"] == 2500
    assert retry["options"]["temperature"] == .5 and retry["options"]["repeat_penalty"] == 1.1
    assert metrics["generation_options"] == retry["options"]
    assert len(metrics["system_prompt_sha256"]) == len(metrics["schema_sha256"]) == 64


def test_long_profile_is_rejected_before_export_even_without_schema_enforcement():
    spec = cad()
    spec["parts"][0].update(operation="extrude", parameters={"polygon": [
        [0, 0], [10, 0], [20, 5], [25, 10], [20, 20], [15, 25], [5, 25], [0, 20], [-5, 10]], "height": 5})
    content = reply(spec)["message"]["content"]
    with pytest.raises(ValueError, match="at most 8"):
        _decode_envelope(content)


def test_model_identity_retains_only_blob_hashes_not_private_modelfile_paths():
    language = "a" * 64; projector = "b" * 64
    with patch("make3d.sketch._request", return_value={**VISION,
               "modelfile": "FROM private-path/sha256-" + language + "\nADAPTER private-path/sha256-" + projector}):
        status = vision_status()
    assert status["model_blob_sha256"] == [language, projector]
    assert "private-path" not in json.dumps(status)
