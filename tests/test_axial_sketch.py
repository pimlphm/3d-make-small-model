import base64
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from make3d.axial_sketch import axial_output_schema, build_axial_sketch, classify_sketch, generate_axial_recipe
from make3d.concept import compile_concept_recipe, expand_concept_recipe
from make3d.sketch import build_sketch


VISION = {"capabilities": ["completion", "vision"], "details": {"family": "qwen35"}}


def sketch(tmp_path):
    path = tmp_path / "drawing.png"
    Image.new("RGB", (96, 64), "white").save(path)
    return path


def recipe():
    return {"name": "ImageEngine", "model_kind": "turbofan", "length_mm": 720, "diameter_mm": 160,
            "compressor_stages": 3, "turbine_stages": 1,
            "fan_blade_count": 16, "compressor_blade_count": 16, "turbine_blade_count": 16,
            "core_ratio": .5, "shaft_ratio": .05, "rear_ratio": .75,
            "compressor_start_fraction": .22, "compressor_end_fraction": .5,
            "turbine_start_fraction": .72, "turbine_end_fraction": .88,
            "assumptions": ["Unmarked blade count and hidden axial depth are conceptual."]}


def reply(value):
    return {"done": True, "done_reason": "stop", "model": "make3d:9b-vision", "eval_count": 100,
            "message": {"content": json.dumps(value)}}


def axial_reply(value=None):
    return reply({"observed_features": ["Three compressor rows and one turbine row in a turbofan outline"],
                  "interpretation": "A turbofan concept with visible total dimensions and stage counts.", "recipe": value or recipe()})


def decision(workflow):
    return {"workflow": workflow, "observed_features": ["A visible mechanical outline"],
            "reason": "Tool selected from the attached drawing."}


def test_classifier_uses_the_same_model_image_not_filename_or_prompt_keywords(tmp_path):
    path = sketch(tmp_path)
    with patch("make3d.axial_sketch._request", side_effect=[reply(decision("cad"))]) as request, \
            patch("make3d.axial_sketch.vision_status", return_value={"model": "same-custom:9b", "vision": True}):
        result, metrics = classify_sketch(path, "Build an engine", model="same-custom:9b")
    payload = request.call_args.args[2]
    assert result["workflow"] == "cad" and payload["model"] == "same-custom:9b"
    assert payload["messages"][1]["images"]
    assert payload["keep_alive"] == "2m"
    assert base64.b64decode(payload["messages"][1]["images"][0]).startswith(b"\x89PNG")
    assert "drawing.png" not in json.dumps(payload)
    assert metrics["source"] == "local-ollama-image-workflow-selection"


@pytest.mark.parametrize(("features", "expected"), [
    (["Drawing title: Turbo-fan Engine", "Front fan", "Low-pressure compressor", "High-pressure compressor"],
     "axial_assembly"),
    (["Drawing title: Ducted axial fan", "One wheel", "No compressor or turbine stages"], "axial_fan"),
    (["Drawing title: Centrifugal Pump", "Volute and impeller"], "centrifugal_pump"),
    (["Drawing title: Centrifugal Compressor", "Impeller and diffuser"], "centrifugal_compressor"),
    (["Drawing title: Industrial Gas Turbine", "Combustor and a generator"], "industrial_gas_turbine"),
    (["设备名称 电动机", "定子绕组与转子"], "electric_motor"),
    (["Multiple rotor stages with blades", "Text label 'GAS TURBINE / 24 ROTORS'"], "gas_turbine_rotor"),
    (["Drawing title: Centrifugal Pump", "Volute and impeller", "Coupled electric motor", "Stator winding"], "axial_fan"),
])
def test_classifier_reconciles_turbofan_evidence_without_overriding_a_single_wheel(tmp_path, features, expected):
    original = {**decision("axial_fan"), "observed_features": features}
    with patch("make3d.axial_sketch._request", return_value=reply(original)), \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}):
        result, metrics = classify_sketch(sketch(tmp_path))
    assert result["workflow"] == expected
    assert json.loads(metrics["response"]["message"]["content"]) == original
    assert ("evidence_route_correction" in metrics) == (expected != "axial_fan")


def test_recipe_is_real_model_output_and_preserves_requested_dimensions_and_counts(tmp_path):
    with patch("make3d.axial_sketch._request", return_value=axial_reply()) as request, \
            patch("make3d.axial_sketch.vision_status", return_value={"model": "make3d:9b-vision", "vision": True}):
        result, metrics = generate_axial_recipe(sketch(tmp_path), "Honor dimensions")
    assert result["length_mm"] == 720 and result["diameter_mm"] == 160
    assert result["compressor_stages"] == 3 and result["turbine_stages"] == 1
    assert metrics["attempts"][0]["content"] == axial_reply()["message"]["content"]
    payload = request.call_args.args[2]
    assert payload["options"]["num_predict"] == 1200 and payload["keep_alive"] == 0
    assert payload["messages"][1]["images"]
    assert len(metrics["recipe_sha256"]) == 64


def test_invalid_recipe_is_repaired_with_bounded_context_and_original_image(tmp_path):
    invalid = recipe(); invalid["compressor_stages"] = -1
    with patch("make3d.axial_sketch._request", side_effect=[axial_reply(invalid), axial_reply()]) as request, \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}):
        result, metrics = generate_axial_recipe(sketch(tmp_path))
    assert result["compressor_stages"] == 3
    assert len(metrics["attempts"]) == 2
    retry = request.call_args.args[2]
    assert retry["messages"][1]["images"] and len(retry["messages"][-1]["content"]) < 2300
    assert not any(message["role"] == "assistant" for message in retry["messages"])


def test_axial_schema_is_small_without_mutating_public_tool_limits():
    from make3d.concept import CONCEPT_SCHEMA
    before = json.dumps(CONCEPT_SCHEMA, sort_keys=True)
    schema = axial_output_schema()
    assert schema["properties"]["recipe"]["properties"]["assumptions"]["maxItems"] == 6
    assert "stage_groups" not in schema["properties"]["recipe"]["properties"]
    assert before == json.dumps(CONCEPT_SCHEMA, sort_keys=True)


def test_failed_recipe_never_turns_into_an_authored_reference(tmp_path):
    invalid = recipe(); invalid["length_mm"] = -1
    with patch("make3d.axial_sketch._request", return_value=axial_reply(invalid)), \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}):
        with pytest.raises(RuntimeError, match="valid axial recipe") as result:
            generate_axial_recipe(sketch(tmp_path), max_attempts=1)
    assert result.value.attempts[0]["validation_error"]


def test_build_saves_model_recipe_and_procedural_defaults_separately(tmp_path):
    original = sketch(tmp_path)

    def export(value, output):
        output.mkdir(parents=True)
        model = output / "model.json"; model.write_text(json.dumps(compile_concept_recipe(value)))
        glb = output / "model.glb"; glb.write_bytes(b"glTF-mocked-unit-test")
        return {"model_json": str(model), "glb": str(glb)}

    with patch("make3d.axial_sketch._request", return_value=axial_reply()), \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}), \
            patch("make3d.concept.export_concept_recipe", side_effect=export):
        result = build_axial_sketch(original, "Build", tmp_path / "result")
    stored = json.loads((tmp_path / "result/sketch-receipt.json").read_text(encoding="utf-8"))
    assert stored["recipe"] == result["recipe"]
    assert stored["recipe"]["compressor_stages"] == 3 and stored["recipe"]["length_mm"] == 720
    assert len(stored["spec"]["parts"]) > len(stored["expanded_axial_recipe"]["stage_groups"])
    assert stored["procedural_tool"]["neural_reconstruction"] is False
    assert stored["procedural_tool"]["inferred_defaults"]
    assert stored["procedural_tool"]["preserved_facts"] == {
        "length_mm": 720, "diameter_mm": 160, "compressor_stages": 3, "turbine_stages": 1}
    assert "constraint_corrections" in stored["procedural_tool"]
    assert stored["image"]["original_sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
    assert stored["weights_updated"] is False


def test_compiler_corrections_do_not_rewrite_model_measured_dimensions_or_counts(tmp_path):
    inferred = recipe(); inferred["core_ratio"] = .9; inferred["rear_ratio"] = .3
    with patch("make3d.axial_sketch._request", return_value=axial_reply(inferred)), \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}):
        raw, metrics = generate_axial_recipe(sketch(tmp_path))
    expansion = expand_concept_recipe(raw)
    assert raw["core_ratio"] == .9 and raw["rear_ratio"] == .3
    assert expansion["corrections"]
    assert expansion["axial_recipe"]["dimensions"]["length"] == 720
    assert max(expansion["axial_recipe"]["dimensions"]["front_radius"],
               expansion["axial_recipe"]["dimensions"]["rear_radius"]) == 80
    kinds = {group["kind"]: group["stage_count"] for group in expansion["axial_recipe"]["stage_groups"]}
    assert kinds["compressor"] == 3 and kinds["turbine"] == 1


@pytest.mark.parametrize("choice", ["axial_assembly", "cad"])
def test_default_auto_dispatches_only_by_real_vision_decision(tmp_path, choice):
    path = sketch(tmp_path)
    output = tmp_path / "result"; output.mkdir()
    receipt_path = output / "sketch-receipt.json"
    result = {"status": "complete", "receipt": str(receipt_path), "spec": {"name": "Test"}}
    with patch("make3d.axial_sketch.classify_sketch", return_value=(decision(choice), {"source": "real-image-selector"})), \
            patch("make3d.engine_pipeline.build_engine_sketch", return_value=result) as axial, \
            patch("make3d.sketch.build_cad_sketch", return_value=result) as generic:
        saved = build_sketch(path, "Identical prompt for different images", output)
    assert axial.called == (choice == "axial_assembly")
    assert generic.called == (choice == "cad")
    assert saved["workflow_selection"]["decision"]["workflow"] == choice
    assert receipt_path.is_file()


def test_explicit_generic_workflow_skips_classifier_without_changing_image_generation(tmp_path):
    with patch("make3d.axial_sketch.classify_sketch") as classify, \
            patch("make3d.sketch.build_cad_sketch", return_value={"status": "test"}) as generic:
        result = build_sketch(sketch(tmp_path), "Build", tmp_path / "out", workflow="cad")
    classify.assert_not_called(); generic.assert_called_once()
    assert result["status"] == "test"


def test_auto_machine_sketch_preserves_drawn_dimensions_and_retains_image_on_retry(tmp_path):
    source = sketch(tmp_path)
    measured = {"name": "DrawingPump", "family": "centrifugal_pump",
                "dimensions_mm": {"length": 560, "outer_diameter": 360, "shaft_diameter": None,
                                  "port_diameter": 90},
                "counts": {"compressor_stages": None, "turbine_stages": None, "impeller_blades": 7},
                "observations": ["Curved impeller blades and a tangential discharge"]}
    wrong_family = {**measured, "family": "electric_motor"}
    with patch("make3d.axial_sketch._request", return_value=reply(decision("centrifugal_pump"))) as classify, \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}), \
            patch("make3d.machine_sketch._request", side_effect=[reply(wrong_family), reply(measured)]) as read, \
            patch("make3d.machine_sketch.export_rotating_machine",
                  return_value={"spec": {"name": "DrawingPump"}, "report": {"family": "centrifugal_pump"},
                                "files": {}}) as export:
        result = build_sketch(source, "", tmp_path / "machine")
    assert "centrifugal_pump" in classify.call_args.args[2]["format"]["properties"]["workflow"]["enum"]
    assert read.call_count == 2
    request = read.call_args.args[2]
    assert request["format"]["properties"]["family"]["enum"] == ["centrifugal_pump"]
    assert request["messages"][1]["images"] == classify.call_args.args[2]["messages"][1]["images"]
    assert export.call_args.args[0] == measured
    assert result["workflow"] == "rotating_machine"
    assert json.loads(Path(result["files"]["machine_recipe"]).read_text(encoding="utf-8")) == measured
    assert Path(result["files"]["machine_input"]).read_bytes() == base64.b64decode(request["messages"][1]["images"][0])
    assert json.loads(Path(result["receipt"]).read_text(encoding="utf-8"))["workflow_selection"]["decision"] == decision(
        "centrifugal_pump")


def test_real_image_measurements_reach_default_axial_compile_and_export(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples/sketch-engine.png"
    raw = json.loads((source.parent / "generated-engine/semantic-recipe.json").read_text(encoding="utf-8"))
    seen = {}

    def export(value, output, profile=None):
        seen["raw_recipe"], seen["profile"] = value, profile
        output.mkdir(parents=True)
        model = output / "model.json"; model.write_text(json.dumps(compile_concept_recipe(value, profile=profile)))
        return {"model_json": str(model)}

    with patch("make3d.axial_sketch._request", return_value=axial_reply(raw)), \
            patch("make3d.axial_sketch.vision_status", return_value={"vision": True}), \
            patch("make3d.concept.export_concept_recipe", side_effect=export):
        result = build_axial_sketch(source, "Honor the actual sketch", tmp_path / "measured")
    assert seen["raw_recipe"] == raw == result["recipe"]
    assert seen["profile"] is not None
    assert result["profile_measurement"]["status"] == "accepted"
    assert result["measured_profile"]["stations"][-1]["outer_radius"] < .33
    rows = [p for p in result["spec"]["parts"]
            if p["operation"] == "profiled_blade_row" and p["parameters"]["family"] == "turbine"]
    assert [round(p["position"][2] / raw["length_mm"], 6) for p in rows] == result["measured_profile"]["blade_bands"]["turbine"]
    assert result["procedural_tool"]["measurement_overrides_unmeasured_proportions"]
    assert Path(result["files"]["profile_overlay"]).is_file()
