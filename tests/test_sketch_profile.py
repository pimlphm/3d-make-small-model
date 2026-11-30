import copy
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import pytest

from make3d.sketch_profile import (adapt_profile_for_recipe, compare_projected_silhouette,
                                  extract_axial_profile, save_profile_overlay, validate_profile)


ROOT = Path(__file__).resolve().parents[1]


def source_recipe():
    return json.loads((ROOT / "examples/generated-engine/semantic-recipe.json").read_text(encoding="utf-8"))


def test_actual_pencil_contours_and_opposing_edges_are_measured_from_image(tmp_path):
    profile = extract_axial_profile(ROOT / "examples/sketch-engine.png", source_recipe())
    assert profile["fit_origin"] == "automatic-image-measurement"
    assert abs(profile["axis"]["center_y_px"] - 345) < 3
    assert 8 <= len(profile["stations"]) <= 16
    assert .75 < profile["stations"][0]["outer_radius"] < .83
    assert .27 < profile["stations"][-1]["outer_radius"] < .33
    np.testing.assert_allclose(profile["blade_bands"]["compressor"], [.282, .334, .386, .441], atol=.006)
    np.testing.assert_allclose(profile["blade_bands"]["turbine"], [.714, .769], atol=.006)
    assert all(v["method"] == "paired-opposing-blade-edges" for v in profile["blade_evidence"].values())
    assert all("hub_radius" not in p for p in profile["stations"])
    assert profile["normalization"]["annotated_length_diameter_ratio"] == 2
    assert 2.4 < profile["normalization"]["drawing_pixel_length_diameter_ratio"] < 2.6
    assert Path(save_profile_overlay(ROOT / "examples/sketch-engine.png", profile, tmp_path / "overlay.png")).is_file()


@pytest.mark.parametrize("size,center,start,end,radius", [((900, 500), 230, 60, 830, 130),
                                                        ((1120, 620), 310, 90, 1030, 160)])
def test_other_dimensions_and_shifted_axes_do_not_receive_example_pixel_coordinates(tmp_path, size, center, start, end, radius):
    image = Image.new("RGB", size, "#fcfbf7")
    draw = ImageDraw.Draw(image)
    stations = [(0, .72), (.13, 1), (.32, .96), (.67, .70), (1, .35)]
    for sign in (-1, 1):
        for offset in (0, -6):
            draw.line([(start + z * (end - start), center + sign * (r * radius + offset))
                       for z, r in stations], fill="#333333", width=2)
    draw.line((start - 20, center, end + 25, center), fill="#333333", width=1)
    draw.text((size[0] * .35, 15), "AXIAL SECTION", fill="#111111")
    draw.line((size[0] * .4, 35, size[0] * .52, center - radius * .6), fill="#333333")
    path = tmp_path / "unseen-drawing.png"; image.save(path)
    profile = extract_axial_profile(path, source_recipe())
    assert abs(profile["axis"]["center_y_px"] - center) <= 1
    assert abs(profile["axis"]["start_x_px"] - start) <= 3
    assert abs(profile["axis"]["end_x_px"] - end) <= 3
    assert .68 < profile["stations"][0]["outer_radius"] < .77
    assert .32 < profile["stations"][-1]["outer_radius"] < .39
    assert profile["blade_bands"] == {}
    assert "ambiguous" in " ".join(profile["warnings"])


def test_blank_or_vertical_images_do_not_receive_authored_reference_profiles(tmp_path):
    path = tmp_path / "blank.png"; Image.new("RGB", (900, 500), "white").save(path)
    with pytest.raises(ValueError, match="insufficient"):
        extract_axial_profile(path, source_recipe())
    Image.new("RGB", (500, 900), "white").save(path)
    with pytest.raises(ValueError, match="horizontal"):
        extract_axial_profile(path, source_recipe())


def test_parameter_edit_preserves_measured_shape_and_discloses_new_row_positions():
    recipe = source_recipe()
    profile = extract_axial_profile(ROOT / "examples/sketch-engine.png", recipe)
    original = copy.deepcopy(profile)
    recipe.update(length_mm=1800, diameter_mm=900, compressor_stages=2, turbine_stages=1)
    adapted = adapt_profile_for_recipe(profile, recipe)
    assert profile == original
    assert adapted["stations"] == original["stations"]
    assert adapted["normalization"]["length_mm"] == 1800
    assert len(adapted["blade_bands"]["compressor"]) == 2
    assert len(adapted["blade_bands"]["turbine"]) == 1
    assert "user-count-edit" in adapted["blade_evidence"]["compressor"]["method"]
    assert len(adapted["user_edits"]) == 4


def test_stage_count_roundtrip_restores_original_measured_positions():
    recipe = source_recipe()
    original = extract_axial_profile(ROOT / "examples/sketch-engine.png", recipe)
    collapsed = adapt_profile_for_recipe(original, {**recipe, "compressor_stages": 1, "turbine_stages": 1})
    restored = adapt_profile_for_recipe(collapsed, recipe)
    assert restored["blade_bands"] == original["blade_bands"]
    assert restored["blade_evidence"] == original["blade_evidence"]
    assert restored["original_measured_blade_bands"] == original["blade_bands"]
    assert restored["stations"] == original["stations"]


def test_genuinely_single_observed_row_expansion_discloses_semantic_interval():
    recipe = source_recipe()
    profile = extract_axial_profile(ROOT / "examples/sketch-engine.png", recipe)
    profile["blade_bands"]["turbine"] = [.75]
    profile["blade_evidence"]["turbine"] = {"method": "one-observed-band"}
    expanded = adapt_profile_for_recipe(profile, {**recipe, "turbine_stages": 3,
                                                 "turbine_start_fraction": .70, "turbine_end_fraction": .82})
    assert expanded["blade_bands"]["turbine"] == pytest.approx([.70, .76, .82])
    assert "original-single-row" in expanded["blade_evidence"]["turbine"]["method"]
    restored = adapt_profile_for_recipe(expanded, {**recipe, "turbine_stages": 1})
    assert restored["blade_bands"]["turbine"] == [.75]


def test_profile_validator_rejects_hidden_count_changes_and_nonfinite_inputs():
    profile = extract_axial_profile(ROOT / "examples/sketch-engine.png", source_recipe())
    invalid = copy.deepcopy(profile); invalid["blade_bands"]["compressor"].pop()
    with pytest.raises(ValueError, match="stage counts"):
        validate_profile(invalid, source_recipe())
    invalid = copy.deepcopy(profile); invalid["stations"][3]["z"] = float("nan")
    with pytest.raises(ValueError, match="positions"):
        validate_profile(invalid)


def test_metric_measures_exported_mesh_and_detects_wrong_rear_taper(tmp_path):
    import trimesh
    profile = extract_axial_profile(ROOT / "examples/sketch-engine.png", source_recipe())
    measured = np.array(profile["measured_outer_samples"])
    radius = profile["normalization"]["diameter_mm"] / 2
    length = profile["normalization"]["length_mm"]
    outlines = {"matching": np.column_stack([measured[:, 1] * radius, measured[:, 0] * length]),
                "wrong": np.array([[radius, 0], [radius * .75, length]])}
    results = {}
    for name, outline in outlines.items():
        polygon = np.vstack([outline, [0, length], [0, 0]])
        mesh = trimesh.creation.revolve(polygon, sections=64)
        mesh.apply_scale(.001)
        path = tmp_path / (name + ".glb"); mesh.export(path)
        results[name] = compare_projected_silhouette(profile, path, tmp_path, label=name)
    assert results["matching"]["silhouette_iou"] > .99
    assert results["wrong"]["silhouette_iou"] < .90
    assert results["wrong"]["mean_radial_error_fraction_of_R"] > .10
    assert results["matching"]["general_3d_accuracy_claim"] is False
