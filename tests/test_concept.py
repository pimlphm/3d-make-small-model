"""Semantic machine facts remain exact while internal guesses are constrained."""
import copy
import json
from pathlib import Path
import random

import numpy as np
import pytest

from make3d.concept import (compile_concept_recipe, expand_concept_recipe,
                            export_concept_recipe, validate_concept_recipe)


def recipe():
    return {"name": "observed_engine", "model_kind": "turbofan",
            "length_mm": 2400, "diameter_mm": 1200,
            "compressor_stages": 4, "turbine_stages": 2,
            "fan_blade_count": 24, "compressor_blade_count": 24, "turbine_blade_count": 24,
            "core_ratio": .5, "shaft_ratio": .05, "rear_ratio": .75,
            "compressor_start_fraction": .22, "compressor_end_fraction": .5,
            "turbine_start_fraction": .72, "turbine_end_fraction": .88,
            "assumptions": ["Length, diameter and rotor-stage counts are drawing facts; unseen proportions are assumptions."]}


def test_coupled_internal_guesses_are_corrected_without_changing_observed_facts():
    source = recipe()
    source.update(core_ratio=.95, shaft_ratio=.4, rear_ratio=.2,
                  compressor_start_fraction=.9, compressor_end_fraction=.1,
                  turbine_start_fraction=.2, turbine_end_fraction=.05)
    original = copy.deepcopy(source)
    expanded = expand_concept_recipe(source)
    assert source == original
    assert expanded["recipe"] == original
    axial = expanded["axial_recipe"]
    assert axial["dimensions"]["length"] == 2400
    assert axial["dimensions"]["front_radius"] == 600
    assert axial["dimensions"]["rear_radius"] == 120  # supplied rear silhouette preserved
    assert [g["stage_count"] for g in axial["stage_groups"]] == [1, 4, 2]
    changed_fields = {c["field"] for c in expanded["corrections"]}
    assert changed_fields == {"core_ratio", "shaft_ratio", "compressor_start_fraction",
                              "compressor_end_fraction", "turbine_start_fraction", "turbine_end_fraction"}
    assert all(c["requested"] != c["used"] and c["reason"] for c in expanded["corrections"])
    assert not changed_fields & {"length_mm", "diameter_mm", "compressor_stages", "turbine_stages", "rear_ratio"}


def test_circumferential_stage_confusion_uses_disclosed_minimum_without_rewriting_raw_recipe():
    source = recipe()
    source.update(compressor_blade_count=4, turbine_blade_count=8)
    original = copy.deepcopy(source)
    expanded = expand_concept_recipe(source)
    assert source == original == expanded["recipe"]
    groups = {g["kind"]: g for g in expanded["axial_recipe"]["stage_groups"]}
    assert groups["compressor"]["stage_count"] == 4
    assert groups["turbine"]["stage_count"] == 2
    assert groups["compressor"]["blade_count"] == groups["turbine"]["blade_count"] == 16
    corrections = {c["field"]: c for c in expanded["corrections"]}
    assert corrections["compressor_blade_count"]["requested"] == 4
    assert corrections["compressor_blade_count"]["used"] == 16
    assert "not axial stage counts" in corrections["compressor_blade_count"]["reason"]
    cad = compile_concept_recipe(source)
    rows = [p for p in cad["parts"]
            if p["operation"] == "profiled_blade_row" and p["parameters"]["family"] in {"compressor", "turbine"}]
    assert len(rows) == 6
    assert all(p["parameters"]["count"] == 16 for p in rows)


def test_complete_shells_and_disclosed_defaults_are_in_the_compiled_model():
    cad = compile_concept_recipe(recipe())
    rows = [p for p in cad["parts"] if p["operation"] == "profiled_blade_row"]
    assert len([p for p in rows if p["name"].startswith("compressor_rotor_")]) == 4
    assert len([p for p in rows if p["name"].startswith("turbine_rotor_")]) == 2
    assert len(rows) == 7 and all(p["parameters"]["count"] == 24 for p in rows)
    assert {"outer_casing", "core_casing", "core_rotor_drum", "inlet_spinner", "inlet_lip"} <= {p["name"] for p in cad["parts"]}
    covers = [p for p in cad["parts"] if p["operation"] == "revolve"]
    assert len(covers) >= 4
    assert all(p["parameters"]["angle"] == 360 and p["color"][3] == 1 for p in covers)
    assert "120-degree cutaway" not in " ".join(cad["assumptions"])
    notes = " ".join(cad["assumptions"])
    assert "preserved exactly" in notes
    assert "not neural reconstruction" in notes
    assert "full 360-degree solids" in notes.lower()


def test_independent_fraction_inputs_compile_at_extremes():
    # A deterministic sample of independent model guesses must not require the
    # small model to solve coupled radius or axial interval inequalities.
    rng = random.Random(27)
    for _ in range(40):
        source = recipe()
        source.update(length_mm=rng.choice([40, 2400, 20000]), diameter_mm=rng.choice([20, 1200, 20000]),
                      compressor_stages=rng.randint(1, 6), turbine_stages=rng.randint(1, 4),
                      core_ratio=rng.uniform(.05, .95), shaft_ratio=rng.uniform(.001, .4),
                      rear_ratio=rng.uniform(.2, 1), compressor_start_fraction=rng.random(),
                      compressor_end_fraction=rng.random(), turbine_start_fraction=rng.random(),
                      turbine_end_fraction=rng.random(), compressor_blade_count=8, turbine_blade_count=8)
        cad = compile_concept_recipe(source)
        assert cad["units"] == "mm"
        assert len(cad["parts"]) <= 96

    crowded = recipe()
    crowded.update(length_mm=40, diameter_mm=1200, compressor_stages=6, compressor_end_fraction=.34)
    cad = compile_concept_recipe(crowded)
    stators = {part["name"] for part in cad["parts"] if part["name"].startswith("compressor_stator_")}
    rotors = [part for part in cad["parts"]
              if part["operation"] == "profiled_blade_row" and part["parameters"]["family"] == "compressor"]
    assert stators == {"compressor_stator_1"}
    assert [part["position"][2] for part in rotors] == pytest.approx(np.linspace(8.8, 13.6, 6))
    assert all(part["parameters"]["count"] == 24 for part in rotors)
    disclosure = next(note for note in cad["assumptions"] if "Insufficient rotor spacing" in note)
    assert "compressor_stator_2" in disclosure and "compressor_stator_6" in disclosure


@pytest.mark.parametrize("kind,c,t", [("axial_compressor", 3, 0), ("axial_turbine", 0, 2)])
def test_other_supported_categories_do_not_become_turbofans(kind, c, t):
    source = recipe()
    source.update(model_kind=kind, compressor_stages=c, turbine_stages=t)
    expanded = expand_concept_recipe(source)
    assert [g["stage_count"] for g in expanded["axial_recipe"]["stage_groups"]] == [c or t]
    assert all(g["kind"] != "fan" for g in expanded["axial_recipe"]["stage_groups"])
    cad = compile_concept_recipe(source)
    assert not any("combustor" in p["name"] for p in cad["parts"])


@pytest.mark.parametrize("mutation", [
    lambda r: r.update(compressor_stages=0),
    lambda r: r.update(turbine_stages=True),
    lambda r: r.update(turbine_stages=2.0),
    lambda r: r.update(model_kind="bracket"),
    lambda r: r.update(length_mm=float("nan")),
    lambda r: r.update(rear_ratio=1.2),
    lambda r: r.update(compressor_stages=12, turbine_stages=12, compressor_blade_count=64, turbine_blade_count=64),
])
def test_observed_fact_contradictions_and_budget_errors_are_not_silently_repaired(mutation):
    source = recipe()
    mutation(source)
    with pytest.raises(ValueError):
        validate_concept_recipe(source)


def test_real_export_preserves_observed_bounds_and_source_receipt(tmp_path):
    pytest.importorskip("cadquery")
    source = recipe()
    source.update(model_kind="axial_compressor", length_mm=200, diameter_mm=120,
                  compressor_stages=1, turbine_stages=0, compressor_blade_count=4,
                  core_ratio=.9, shaft_ratio=.4, rear_ratio=.6)
    files = export_concept_recipe(source, tmp_path)
    saved = json.loads(Path(files["semantic_recipe"]).read_text(encoding="utf-8"))
    receipt = json.loads(Path(files["constraint_receipt"]).read_text(encoding="utf-8"))
    report = json.loads(Path(files["report"]).read_text(encoding="utf-8"))
    assert saved == source
    assert receipt["preserved_observations"] == {"length_mm": 200, "diameter_mm": 120,
                                                 "compressor_stages": 1, "turbine_stages": 0}
    assert receipt["corrections"]
    assert not receipt["weights_updated"] and not receipt["general_neural_reconstruction"]
    assert report["step_roundtrip_verified"]
    np.testing.assert_allclose(report["bounds_mm"], [[-60, -60, 0], [60, 60, 200]], atol=1e-4)
    cad = json.loads(Path(files["model_json"]).read_text(encoding="utf-8"))
    assert all(p["parameters"]["angle"] == 360 for p in cad["parts"] if p["operation"] == "revolve")
