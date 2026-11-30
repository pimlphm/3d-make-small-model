"""Lightweight recipe checks; no CAD kernel or local model is started here."""
import copy
import json

import pytest

from make3d.mechanical import compile_axial_recipe, validate_axial_recipe


def engine_recipe():
    return {"name": "observed_machine", "model_kind": "turbofan", "units": "mm",
            "dimensions": {"length": 2400, "front_radius": 600, "rear_radius": 440,
                           "core_radius": 300, "wall_thickness": 8, "shaft_radius": 40},
            "stage_groups": [
                {"name": "fan", "kind": "fan", "stage_count": 1, "start_z": 160,
                 "end_z": 160, "root_radius": 150, "tip_radius": 560,
                 "tip_radius_end": 560, "blade_count": 24},
                {"name": "compressor", "kind": "compressor", "stage_count": 4,
                 "start_z": 600, "end_z": 1150, "root_radius": 130, "tip_radius": 270,
                 "tip_radius_end": 240, "blade_count": 20},
                {"name": "turbine", "kind": "turbine", "stage_count": 2,
                 "start_z": 1700, "end_z": 2050, "root_radius": 140, "tip_radius": 245,
                 "tip_radius_end": 280, "blade_count": 24}],
            "assumptions": ["D1200 and L2400 are supplied dimensions; unseen radii are conceptual."]}


def test_recipe_controls_dimensions_stage_counts_and_coordinates():
    recipe = engine_recipe()
    source = copy.deepcopy(recipe)
    model = compile_axial_recipe(recipe)
    assert recipe == source
    assert model["name"] == recipe["name"]
    assert len(model["parts"]) == 27
    assert sum(p["parameters"].get("count", 1) for p in model["parts"]) == 318
    rotors = [p for p in model["parts"] if p["operation"] == "blade_row" and p["name"].endswith("_blades")]
    assert len(rotors) == 7
    assert [p["position"][2] for p in rotors] == pytest.approx([160, 600, 600 + 550/3, 600 + 1100/3, 1150, 1700, 2050])
    assert [p["parameters"]["tip_radius"] for p in rotors] == pytest.approx([560, 270, 260, 250, 240, 245, 280])
    cover = next(p for p in model["parts"] if p["name"] == "outer_cover")
    assert max(point[0] for point in cover["parameters"]["profile"]) == 600
    assert max(point[1] for point in cover["parameters"]["profile"]) == 2400


def test_other_machine_recipe_is_not_replaced_by_an_engine():
    recipe = engine_recipe()
    recipe.update(name="small_pump", model_kind="axial_pump")
    recipe["dimensions"] = {"length": 600, "front_radius": 90, "rear_radius": 80,
                            "core_radius": 55, "wall_thickness": 2, "shaft_radius": 8}
    recipe["stage_groups"] = [{"name": "impellers", "kind": "rotor", "stage_count": 2,
                               "start_z": 200, "end_z": 400, "root_radius": 15,
                               "tip_radius": 45, "tip_radius_end": 42, "blade_count": 8}]
    model = compile_axial_recipe(recipe)
    assert len(model["parts"]) == 9
    assert sum(p["parameters"].get("count", 1) for p in model["parts"]) == 23
    assert not any("combustor" in p["name"] or "guide" in p["name"] for p in model["parts"])
    assert max(point[1] for point in model["parts"][0]["parameters"]["profile"]) == 600


def test_compiler_defaults_are_disclosed_and_source_hash_is_deterministic():
    recipe = engine_recipe()
    a = compile_axial_recipe(recipe)
    b = compile_axial_recipe(json.loads(json.dumps(recipe)))
    assert a == b
    notes = " ".join(a["assumptions"])
    assert "source recipe SHA256" in notes
    assert "procedural assumptions" in notes
    assert "not inferred aerodynamic design" in notes
    assert "No unseen dimensions are measured from an image" in notes
    recipe["stage_groups"][1]["stage_count"] = 3
    assert compile_axial_recipe(recipe) != a


@pytest.mark.parametrize("mutation", [
    lambda r: r["dimensions"].update(length=float("nan")),
    lambda r: r["dimensions"].update(core_radius=700),
    lambda r: r["stage_groups"][0].update(root_radius=20),
    lambda r: r["stage_groups"][1].update(tip_radius=400),
    lambda r: r["stage_groups"][1].update(stage_count=True),
    lambda r: r["stage_groups"][0].update(start_z=2000, end_z=2000),
    lambda r: r["stage_groups"][0].update(blade_count=120),
    lambda r: r.update(python="import os"),
])
def test_invalid_or_unbounded_recipe_rejected(mutation):
    recipe = engine_recipe()
    mutation(recipe)
    with pytest.raises(ValueError):
        validate_axial_recipe(recipe)
