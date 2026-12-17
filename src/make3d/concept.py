"""Typed image facts expanded by a disclosed procedural machine concept tool.

Observed length, diameter and rotor-stage counts are never corrected. Unmeasured
internal proportions are constrained to a feasible layout before the existing
axial CAD compiler is called. This is not general neural 3D reconstruction.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from .cad import validate_cad
from .mechanical import compile_axial_recipe, validate_axial_recipe

MODEL_KINDS = ("turbofan", "axial_compressor", "axial_turbine")
NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,39}$"


def _number_schema(low, high):
    return {"type": "number", "minimum": low, "maximum": high}


_PROPERTIES = {
    "name": {"type": "string", "pattern": NAME_PATTERN},
    "model_kind": {"type": "string", "enum": list(MODEL_KINDS)},
    "length_mm": _number_schema(40, 20000),
    "diameter_mm": _number_schema(20, 20000),
    "compressor_stages": {"type": "integer", "minimum": 0, "maximum": 12},
    "turbine_stages": {"type": "integer", "minimum": 0, "maximum": 12},
    "fan_blade_count": {"type": "integer", "minimum": 4, "maximum": 64},
    "compressor_blade_count": {"type": "integer", "minimum": 4, "maximum": 64},
    "turbine_blade_count": {"type": "integer", "minimum": 4, "maximum": 64},
    "core_ratio": _number_schema(.05, .95),
    "shaft_ratio": _number_schema(.001, .4),
    "rear_ratio": _number_schema(.2, 1),
    "compressor_start_fraction": _number_schema(0, 1),
    "compressor_end_fraction": _number_schema(0, 1),
    "turbine_start_fraction": _number_schema(0, 1),
    "turbine_end_fraction": _number_schema(0, 1),
    "assumptions": {"type": "array", "maxItems": 8,
                    "items": {"type": "string", "minLength": 1, "maxLength": 350}},
}
CONCEPT_SCHEMA = {"type": "object", "additionalProperties": False,
                  "required": list(_PROPERTIES), "properties": _PROPERTIES}


def validate_concept_recipe(recipe: Any) -> dict:
    """Validate independent typed fields. Family contradictions are not repaired."""
    if not isinstance(recipe, dict) or set(recipe) != set(_PROPERTIES):
        raise ValueError("The concept recipe must contain exactly the typed CONCEPT_SCHEMA fields")
    if not isinstance(recipe["name"], str) or not re.fullmatch(NAME_PATTERN, recipe["name"]):
        raise ValueError("Invalid concept name")
    if recipe["model_kind"] not in MODEL_KINDS:
        raise ValueError("This concept tool supports turbofan, axial_compressor and axial_turbine only")
    result = {"name": recipe["name"], "model_kind": recipe["model_kind"]}
    for key, schema in _PROPERTIES.items():
        if key in ("name", "model_kind", "assumptions"):
            continue
        value = recipe[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not schema["minimum"] <= value <= schema["maximum"] or not math.isfinite(value):
            raise ValueError(f"{key} must be a finite number in [{schema['minimum']}, {schema['maximum']}]")
        if schema["type"] == "integer" and not isinstance(value, int):
            raise ValueError(f"{key} must be an integer")
        result[key] = value if schema["type"] == "integer" else float(value)
    c, t, kind = result["compressor_stages"], result["turbine_stages"], result["model_kind"]
    if kind == "turbofan" and (c < 1 or t < 1):
        raise ValueError("A turbofan concept requires positive compressor and turbine stage counts")
    if kind == "axial_compressor" and (c < 1 or t != 0):
        raise ValueError("An axial_compressor requires compressor stages and zero turbine stages")
    if kind == "axial_turbine" and (t < 1 or c != 0):
        raise ValueError("An axial_turbine requires turbine stages and zero compressor stages")
    # Keep user/model stage and blade counts exact. Reject excessive requests
    # instead of silently reducing a measured count to satisfy a CAD budget.
    blade_budget = (result["fan_blade_count"] + 1 if kind == "turbofan" else 0)
    blade_budget += c * (result["compressor_blade_count"] + min(64, result["compressor_blade_count"] + 4) + 1)
    blade_budget += t * (result["turbine_blade_count"] + min(64, result["turbine_blade_count"] + 4) + 1)
    if blade_budget + 8 > 1200:
        raise ValueError("Requested stage and blade counts exceed the 1200-solid concept budget; counts were not changed")
    assumptions = recipe["assumptions"]
    if not isinstance(assumptions, list) or len(assumptions) > 8 or any(
        not isinstance(a, str) or not a.strip() or len(a) > 350 for a in assumptions
    ):
        raise ValueError("assumptions must contain at most 8 nonempty short strings")
    result["assumptions"] = list(assumptions)
    return result


def _bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")


def _write_sidecar(path, payload):
    if path.exists() and path.read_bytes() != payload:
        raise ValueError(f"Existing {path.name} does not match the CAD source")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".concept-", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def expand_concept_recipe(recipe: dict) -> dict:
    """Return semantic source, feasible strict axial recipe and every correction.

    Ratios use maximum external radius as denominator. Axial fractions use
    total length. These internal guesses may be projected; L/D/counts never are.
    """
    recipe = validate_concept_recipe(recipe)
    corrections = []

    def project(key, low, high, reason):
        requested = recipe[key]
        used = max(low, min(high, requested))
        if not math.isclose(requested, used, rel_tol=0, abs_tol=1e-12):
            corrections.append({"field": key, "requested": requested, "used": used, "reason": reason})
        return used

    length, radius = recipe["length_mm"], recipe["diameter_mm"] * .5
    # Preserve the supplied external silhouette, including its rear ratio.
    # Project unmeasured internal proportions downward to fit that silhouette.
    rear_ratio = recipe["rear_ratio"]
    core_ratio = project("core_ratio", .12, min(.72, rear_ratio - .04), "Keep the unmeasured core and wall inside the supplied rear silhouette")
    shaft_ratio = project("shaft_ratio", .01, min(.14, core_ratio * .28), "Keep the unmeasured shaft and rotor roots inside the core")
    wall, core, shaft = radius * .012, radius * core_ratio, radius * shaft_ratio
    kind = recipe["model_kind"]
    circumferential = {key: recipe[key] for key in
                       ("fan_blade_count", "compressor_blade_count", "turbine_blade_count")}
    if kind == "turbofan":
        for key in circumferential:
            circumferential[key] = project(key, 16, 64,
                "Circumferential blade counts are unmeasured concept estimates, not axial stage counts; use the disclosed 16-blade concept minimum")
    groups = []

    if kind == "turbofan":
        comp_start = project("compressor_start_fraction", .18, .42, "Reserve the inlet/fan region")
        comp_end = project("compressor_end_fraction", comp_start + .10, .58, "Provide ordered compressor stages and reserve a combustion region")
        turbine_start = project("turbine_start_fraction", max(comp_end + .12, .66), .83, "Keep turbine stages behind the compressor with a combustion gap")
        turbine_end = project("turbine_end_fraction", turbine_start + .07, .94, "Provide ordered turbine stages and an outlet region")
        fan_z = min(.10, comp_start * .5) * length
        groups.append({"name": "fan", "kind": "fan", "stage_count": 1,
                       "start_z": fan_z, "end_z": fan_z,
                       "root_radius": max(shaft * 1.6, core * .45),
                       "tip_radius": radius * .90, "tip_radius_end": radius * .90,
                       "blade_count": circumferential["fan_blade_count"]})
    elif kind == "axial_compressor":
        comp_start = project("compressor_start_fraction", .10, .55, "Reserve an inlet region")
        comp_end = project("compressor_end_fraction", comp_start + .15, .90, "Provide an ordered nonzero compressor interval")
        turbine_start, turbine_end = 0, 0
    else:
        turbine_start = project("turbine_start_fraction", .10, .55, "Reserve an inlet region")
        turbine_end = project("turbine_end_fraction", turbine_start + .15, .90, "Provide an ordered nonzero turbine interval")
        comp_start, comp_end = 0, 0

    if recipe["compressor_stages"]:
        tip = core - wall * 2.5
        groups.append({"name": "compressor", "kind": "compressor", "stage_count": recipe["compressor_stages"],
                       "start_z": length * comp_start, "end_z": length * comp_end,
                       "root_radius": max(shaft * 1.8, tip * .46),
                       "tip_radius": tip, "tip_radius_end": tip * .88,
                       "blade_count": circumferential["compressor_blade_count"]})
    if recipe["turbine_stages"]:
        tip = core - wall * 2.4
        groups.append({"name": "turbine", "kind": "turbine", "stage_count": recipe["turbine_stages"],
                       "start_z": length * turbine_start, "end_z": length * turbine_end,
                       "root_radius": max(shaft * 1.8, tip * .52),
                       "tip_radius": tip, "tip_radius_end": core - wall * 1.8,
                       "blade_count": circumferential["turbine_blade_count"]})
    source_hash = hashlib.sha256(_bytes(recipe)).hexdigest()
    defaults = [
        "Maximum external radius is supplied diameter/2; wall thickness is 1.2% of that radius.",
        "Core, shaft, rear radii and axial intervals are unmeasured concept proportions with disclosed feasibility projections.",
        "Turbofan implies one front fan at min(10% length, half the compressor start). No other family receives a fan.",
        "Compressor tip radius tapers from core_radius-2.5*wall to 88% of that radius; turbine tips expand from core_radius-2.4*wall to core_radius-1.8*wall.",
        "Rotor root radii clear the shaft; chord, twist, thickness, hubs, guide rows and centerbodies use the public axial-tool rules.",
        "All casing and combustion-wall revolutions are full 360-degree solids. GLB transparency reveals the interior without removing casing geometry.",
    ]
    if kind == "turbofan":
        defaults = [
            "Profiled engine v3 uses measured normalized casing/core contours and opposing blade-edge row centers when available. Missing contours/positions use explicitly procedural concept defaults; this does not establish resemblance to an unseen drawing.",
            "Maximum external radius is the supplied D/2. Shape-preserving sampled contour interpolation retains supplied profile anchors. Annotated L and D establish independent physical scales even if drawing pixels have a different aspect ratio.",
            "Outer wall is min(1.8% maximum radius, 0.6% length); core wall is 72% of that. The inlet lip thickens inward. No shell transparency or permanent physical cutaway is used by this backend.",
            "Missing hub/rotor drum, shaft, spinner, disk, liner, dome, and tail geometry uses disclosed procedural rules. Local root/shaft feasibility limits preserve measured casings, axial centers and requested stage counts.",
            "Blade airfoils use five cambered spanwise loft sections with illustrative 9.5% thickness/chord, stagger, twist and sweep; one assumed guide row precedes each rotor row. These sections are not recovered from the longitudinal drawing.",
            "Unmeasured circumferential blade-count estimates below16 use a disclosed 16-blade concept minimum; the original model values are retained in semantic-recipe.json and every count correction is recorded. Axial rotor-stage counts are never changed.",
            "Expanded axial recipe fractions record feasible fallback guesses; measured row centers override those guesses without rewriting the raw semantic recipe. Exported casings are complete full-circle solids; display clipping is a viewer operation.",
            "The geometry is a visual concept. Combustor internals, penetrations and passages are not engineered or verified for CFD/manufacture.",
        ]
    assumptions = recipe["assumptions"] + [
        f"Semantic concept recipe SHA256 {source_hash}. Length, maximum diameter and compressor/turbine rotor-stage counts are preserved exactly.",
        f"Unmeasured internal proportions underwent {len(corrections)} feasibility projections; see constraint-receipt.json for requested/used values.",
        "This is a parameterized mechanical concept generator controlled by extracted facts. Hidden internals, proportions and blade profiles are procedural assumptions, not neural reconstruction or engineering verification.",
    ]
    axial = validate_axial_recipe({"name": recipe["name"], "model_kind": kind, "units": "mm",
        "dimensions": {"length": length, "front_radius": radius, "rear_radius": radius * rear_ratio,
                       "core_radius": core, "wall_thickness": wall, "shaft_radius": shaft},
        "stage_groups": groups, "assumptions": assumptions})
    return {"recipe": recipe, "axial_recipe": axial, "corrections": corrections, "defaults": defaults}


def compile_concept_recipe(recipe: dict, profile: dict | None = None) -> dict:
    """Compile typed source facts into the bounded CAD language with full casings."""
    expanded = expand_concept_recipe(recipe)
    if profile is not None:
        if expanded["recipe"]["model_kind"] != "turbofan":
            raise ValueError("Measured image contour integration currently supports turbofan concepts only")
        from .sketch_profile import validate_profile
        validate_profile(profile, expanded["recipe"])
    if expanded["recipe"]["model_kind"] == "turbofan":
        from .engine_geometry import compile_engine_geometry
        working = dict(expanded["recipe"])
        dimensions = expanded["axial_recipe"]["dimensions"]
        working["shaft_ratio"] = dimensions["shaft_radius"] / dimensions["front_radius"]
        for group in expanded["axial_recipe"]["stage_groups"]:
            working[group["kind"] + "_blade_count"] = group["blade_count"]
            if group["kind"] in {"compressor", "turbine"}:
                working[group["kind"] + "_start_fraction"] = group["start_z"] / working["length_mm"]
                working[group["kind"] + "_end_fraction"] = group["end_z"] / working["length_mm"]
        cad = compile_engine_geometry(working, profile=profile)
        from .engine_support import complete_engine
        cad = complete_engine(cad)
        cad["assumptions"] += [
            "Length, maximum diameter and compressor/turbine rotor-stage counts are preserved exactly from the original semantic recipe.",
            "The expanded axial recipe records feasibility projections; the profiled engine backend supplies the final geometry. Image-measured row centers and contours override unmeasured semantic proportion guesses when available.",
            "This is not neural reconstruction or a trained replacement model. Full 360-degree solids are exported; viewer section controls only change their display.",
        ]
        if profile is not None:
            cad["assumptions"].append("Measured sketch profile SHA256 " + hashlib.sha256(_bytes(profile)).hexdigest() + "; see measured-sketch-profile.json for source image, automatic measurements, confidence and limitations.")
        return validate_cad(cad)
    cad = compile_axial_recipe(expanded["axial_recipe"])
    shell_names = {"outer_cover", "core_cover", "combustor_outer_wall", "combustor_inner_wall"}
    for part in cad["parts"]:
        if part["name"] in shell_names and part["operation"] == "revolve":
            part["parameters"]["angle"] = 360
            part["color"][3] = .15 if part["name"] == "outer_cover" else .25
    cad["assumptions"] = [
        note.replace("Both covers have a 120-degree cutaway for visibility.",
                     "Concept compiler overrides both covers to full 360-degree solids; transparent preview materials expose the interior.")
            .replace("Both covers have a 120-degree visual cutaway.",
                     "Both covers are full 360-degree solids with transparent preview materials.")
        for note in cad["assumptions"]
    ]
    cad["assumptions"].append("All cover and combustor-wall geometry is complete around 360 degrees. A preview transparency setting does not remove physical casing material.")
    from .engine_support import complete_engine
    return complete_engine(validate_cad(cad))


def export_concept_recipe(recipe: dict, output_dir: str | Path, profile: dict | None = None) -> dict[str, str]:
    """Export actual CAD plus source facts, expanded recipe and correction receipt."""
    from .engine_support import export_engine
    expanded = expand_concept_recipe(recipe)
    cad = compile_concept_recipe(expanded["recipe"], profile=profile)
    files = export_engine(cad, output_dir)
    folder = Path(files["model_json"]).parent
    artifacts = {"semantic_recipe": ("semantic-recipe.json", expanded["recipe"]),
                 "axial_recipe": ("expanded-axial-recipe.json", expanded["axial_recipe"])}
    if profile is not None:
        artifacts["measured_profile"] = ("measured-sketch-profile.json", profile)
    for key, (filename, value) in artifacts.items():
        path = folder / filename
        payload = _bytes(value)
        _write_sidecar(path, payload)
        files[key] = str(path)
    profiled_backend = expanded["recipe"]["model_kind"] == "turbofan"
    requested_rear = expanded["recipe"]["rear_ratio"]
    effective_rear = profile["stations"][-1]["outer_radius"] if profile is not None else requested_rear
    nozzle = next((part for part in cad["parts"] if part["name"] == "exhaust_nozzle_outer"), None)
    if nozzle is not None:
        terminal = max(z for _, z in nozzle["parameters"]["profile"])
        effective_rear = max(r for r, z in nozzle["parameters"]["profile"] if z == terminal) / (expanded["recipe"]["diameter_mm"] / 2)
    receipt = {"tool": "semantic-machine-concept", "tool_version": 3 if profiled_backend else 1,
               "source_recipe_sha256": hashlib.sha256(_bytes(expanded["recipe"])).hexdigest(),
               "axial_recipe_sha256": hashlib.sha256(_bytes(expanded["axial_recipe"])).hexdigest(),
               "source_recipe": "semantic-recipe.json", "expanded_axial_recipe": "expanded-axial-recipe.json",
               "corrections": expanded["corrections"], "procedural_defaults": expanded["defaults"],
               "preserved_observations": {key: expanded["recipe"][key] for key in
                   ("length_mm", "diameter_mm", "compressor_stages", "turbine_stages")},
               "requested_rear_radius_ratio": requested_rear,
               "effective_rear_radius_ratio": effective_rear,
               "correction_scope": "Fallback semantic proportions; accepted image contours and measured blade centers override unmeasured proportion guesses.",
               "cad_postprocessing": ("Profiled engine geometry with full casing solids; viewer section controls do not remove exported material."
                                      if profiled_backend else "Covers and combustor walls changed from axial-tool visualization cutaways to full 360-degree solids with transparent GLB materials."),
               "geometry_backend": ("profiled-engine-v4" if nozzle is not None else "profiled-engine-v3") if profiled_backend else "legacy-axial-v1",
               "expanded_axial_recipe_role": "feasibility projection for fallback dimensions/positions; not the final geometry specification" if profiled_backend else "final axial geometry recipe",
               "measured_profile": "measured-sketch-profile.json" if profile is not None else None,
               "measured_profile_sha256": hashlib.sha256(_bytes(profile)).hexdigest() if profile is not None else None,
               "profile_overrides_unmeasured_guesses": profile is not None,
               "feature_count": len(cad["parts"]),
               "expanded_solids": sum(p["parameters"].get("count", 1) for p in cad["parts"]),
               "general_neural_reconstruction": False, "engineering_design_verified": False,
               "weights_updated": False}
    receipt_path = folder / "constraint-receipt.json"
    _write_sidecar(receipt_path, _bytes(receipt))
    files["constraint_receipt"] = str(receipt_path)
    return files
