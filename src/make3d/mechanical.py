"""A compact, data-only tool for procedural axial-machine concept assemblies.

The caller supplies the machine category, dimensions and ordered blade groups.
This tool expands them into the public CAD language using documented defaults.
It is neither a neural reconstruction model nor a copy of a reference assembly.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from .cad import MAX_PARTS, MAX_SOLIDS, validate_cad

MODEL_KINDS = ("turbofan", "axial_compressor", "axial_turbine", "axial_pump", "rotor_assembly")
STAGE_KINDS = ("fan", "compressor", "turbine", "guide", "rotor")
NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,39}$"


def _number_schema(low, high):
    return {"type": "number", "minimum": low, "maximum": high}


def _object_schema(properties):
    return {"type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}


AXIAL_SCHEMA = _object_schema({
    "name": {"type": "string", "pattern": NAME_PATTERN},
    "model_kind": {"type": "string", "enum": list(MODEL_KINDS)},
    "units": {"type": "string", "enum": ["mm"]},
    "dimensions": _object_schema({
        "length": _number_schema(20, 20000),
        "front_radius": _number_schema(2, 10000),
        "rear_radius": _number_schema(2, 10000),
        "core_radius": _number_schema(1, 10000),
        "wall_thickness": _number_schema(.1, 500),
        "shaft_radius": _number_schema(.1, 5000),
    }),
    "stage_groups": {"type": "array", "minItems": 1, "maxItems": 6,
                     "items": _object_schema({
                         "name": {"type": "string", "pattern": NAME_PATTERN},
                         "kind": {"type": "string", "enum": list(STAGE_KINDS)},
                         "stage_count": {"type": "integer", "minimum": 1, "maximum": 12},
                         "start_z": _number_schema(0, 20000),
                         "end_z": _number_schema(0, 20000),
                         "root_radius": _number_schema(.1, 10000),
                         "tip_radius": _number_schema(.2, 10000),
                         "tip_radius_end": _number_schema(.2, 10000),
                         "blade_count": {"type": "integer", "minimum": 4, "maximum": 64},
                     })},
    "assumptions": {"type": "array", "maxItems": 16,
                    "items": {"type": "string", "minLength": 1, "maxLength": 400}},
})


def _number(value: Any, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number in [{low}, {high}]")
    return float(value)


def _name(value, label):
    if not isinstance(value, str) or not re.fullmatch(NAME_PATTERN, value):
        raise ValueError(f"{label} must be an ASCII identifier of at most 40 characters")
    return value


def validate_axial_recipe(recipe: Any) -> dict:
    """Validate a small caller-supplied recipe without importing a CAD kernel."""
    if not isinstance(recipe, dict) or set(recipe) != set(AXIAL_SCHEMA["required"]):
        raise ValueError("An axial recipe requires exactly name, model_kind, units, dimensions, stage_groups, assumptions")
    if recipe["model_kind"] not in MODEL_KINDS or recipe["units"] != "mm":
        raise ValueError("Unsupported axial machine category or units")
    dimensions = recipe["dimensions"]
    ds = AXIAL_SCHEMA["properties"]["dimensions"]["properties"]
    if not isinstance(dimensions, dict) or set(dimensions) != set(ds):
        raise ValueError("Incorrect axial dimensions fields")
    d = {key: _number(value, ds[key]["minimum"], ds[key]["maximum"], key)
         for key, value in dimensions.items()}
    wall = d["wall_thickness"]
    if d["core_radius"] + wall >= min(d["front_radius"], d["rear_radius"]):
        raise ValueError("core_radius plus wall thickness must fit inside both end radii")
    if wall >= d["core_radius"] * .2 or d["shaft_radius"] + wall >= d["core_radius"]:
        raise ValueError("Wall and shaft must fit inside the core radius")
    raw_groups = recipe["stage_groups"]
    if not isinstance(raw_groups, list) or not 1 <= len(raw_groups) <= 6:
        raise ValueError("stage_groups must contain 1..6 groups")
    gs = AXIAL_SCHEMA["properties"]["stage_groups"]["items"]["properties"]
    groups, names = [], set()
    solids, features, previous_start = 8, 8, -1.0
    for raw in raw_groups:
        if not isinstance(raw, dict) or set(raw) != set(gs):
            raise ValueError("Incorrect blade stage group fields")
        name = _name(raw["name"], "Stage name")
        if name in names or raw["kind"] not in STAGE_KINDS:
            raise ValueError("Stage names must be unique and kinds supported")
        names.add(name)
        group = {"name": name, "kind": raw["kind"]}
        for key in ("stage_count", "blade_count"):
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, int) or not gs[key]["minimum"] <= value <= gs[key]["maximum"]:
                raise ValueError(f"{key} must be an integer within the tool budget")
            group[key] = value
        for key in ("start_z", "end_z", "root_radius", "tip_radius", "tip_radius_end"):
            group[key] = _number(raw[key], gs[key]["minimum"], gs[key]["maximum"], key)
        if not previous_start <= group["start_z"] <= group["end_z"] <= d["length"]:
            raise ValueError("Stage groups must be axially ordered and lie within the assembly length")
        previous_start = group["start_z"]
        if group["stage_count"] > 1 and group["end_z"] - group["start_z"] < d["length"] * .01:
            raise ValueError("Multiple stages require a nonzero axial interval")
        if group["root_radius"] <= d["shaft_radius"] * 1.02:
            raise ValueError("Stage root radius must clear the shaft")
        if min(group["tip_radius"], group["tip_radius_end"]) <= group["root_radius"] + wall:
            raise ValueError("Blade tips must exceed the root radius by more than the wall thickness")
        envelope_radius = min(d["front_radius"] + (d["rear_radius"] - d["front_radius"]) * z / d["length"]
                              for z in (group["start_z"], group["end_z"]))
        if max(group["tip_radius"], group["tip_radius_end"]) > envelope_radius - wall:
            raise ValueError("Blade tips must fit inside the tapered external envelope")
        if group["kind"] not in ("fan", "guide") and max(group["tip_radius"], group["tip_radius_end"]) > d["core_radius"] - wall:
            raise ValueError("Core rotor blades must fit inside core_radius minus wall thickness")
        inferred_guides = group["kind"] in ("compressor", "turbine")
        per_stage = group["blade_count"] + (0 if group["kind"] == "guide" else 1)
        per_stage += min(64, group["blade_count"] + 4) if inferred_guides else 0
        solids += group["stage_count"] * per_stage
        features += group["stage_count"] * ((1 if group["kind"] == "guide" else 2) + int(inferred_guides))
        if solids > MAX_SOLIDS or features > MAX_PARTS:
            raise ValueError("Expanded axial recipe exceeds the CAD solid or feature budget")
        groups.append(group)
    assumptions = recipe["assumptions"]
    if not isinstance(assumptions, list) or len(assumptions) > 16 or any(
        not isinstance(a, str) or not a.strip() or len(a) > 400 for a in assumptions
    ):
        raise ValueError("assumptions must contain at most 16 nonempty short strings")
    return {"name": _name(recipe["name"], "Model name"), "model_kind": recipe["model_kind"],
            "units": "mm", "dimensions": d, "stage_groups": groups, "assumptions": list(assumptions)}


def _recipe_bytes(recipe):
    return json.dumps(recipe, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")


def compile_axial_recipe(recipe: dict) -> dict:
    """Expand the supplied dimensions and stage groups using public concept rules.

    The meridional cover is a straight taper. Covers have a 120-degree visual
    cutaway. Blade section, twist, chord, hubs, optional guide rows and gap walls
    are procedural assumptions, explicitly listed in the returned CAD recipe.
    """
    recipe = validate_axial_recipe(recipe)
    d, groups = recipe["dimensions"], recipe["stage_groups"]
    length, wall, shaft = d["length"], d["wall_thickness"], d["shaft_radius"]
    parts = []
    digest = hashlib.sha256(_recipe_bytes(recipe)).hexdigest()

    def add(name, operation, parameters, z=0, color=(.55, .62, .7, 1)):
        parts.append({"name": name, "operation": operation, "parameters": parameters,
                      "position": [0, 0, z], "rotation": [0, 0, 0], "color": list(color)})

    add("outer_cover", "revolve", {
        "profile": [[d["front_radius"] - wall, 0], [d["front_radius"], 0],
                    [d["rear_radius"], length], [d["rear_radius"] - wall, length]], "angle": 240},
        color=(.62, .69, .77, .55))
    add("main_shaft", "cylinder", {"radius": shaft, "height": length * .92}, length * .04,
        color=(.82, .65, .27, 1))
    core_groups = [g for g in groups if g["kind"] not in ("fan", "guide")]
    core_start = max(0, min(g["start_z"] for g in core_groups) - length * .05) if core_groups else length * .08
    core_end = min(length, max(g["end_z"] for g in core_groups) + length * .08) if core_groups else length * .92
    if core_end - core_start < length * .05:
        core_end = min(length, core_start + length * .05)
    add("core_cover", "revolve", {
        "profile": [[d["core_radius"] - wall, 0], [d["core_radius"], 0],
                    [d["core_radius"], core_end - core_start],
                    [d["core_radius"] - wall, core_end - core_start]], "angle": 240}, core_start,
        color=(.4, .52, .63, .85))

    colors = {"fan": (.45, .7, .84, 1), "compressor": (.31, .61, .78, 1),
              "turbine": (.86, .44, .23, 1), "guide": (.69, .74, .78, 1),
              "rotor": (.5, .63, .7, 1)}
    twist = {"fan": 40, "compressor": 25, "turbine": 28, "guide": -20, "rotor": 20}
    first_rotor, last_rotor = None, None
    for index, group in enumerate(groups):
        n = group["stage_count"]
        span = group["end_z"] - group["start_z"]
        pitch = span / (n - 1) if n > 1 else length * .1
        for stage in range(n):
            t = stage / (n - 1) if n > 1 else .5
            z = group["start_z"] + t * span
            radius = group["tip_radius"] + t * (group["tip_radius_end"] - group["tip_radius"])
            chord = max(.5, min((radius - group["root_radius"]) * .45, length * .08, pitch * .45))
            thickness = max(.02, chord * .07)
            # Keep leading/trailing edges inside the supplied axial envelope.
            z = max(chord * .55, min(length - chord * .55, z))
            prefix = f"g{index}_{group['name'][:28]}_s{stage}"
            if group["kind"] != "guide":
                height = max(.1, min(chord * .32, pitch * .2))
                add(prefix + "_hub", "tube", {"outer_radius": group["root_radius"] + wall * .5,
                    "inner_radius": shaft * 1.01, "height": height}, z - height * .5, colors[group["kind"]])
                if first_rotor is None:
                    first_rotor = (z, group["root_radius"])
                last_rotor = (z, group["root_radius"])
            blade_parameters = {"root_radius": group["root_radius"], "tip_radius": radius,
                                "chord": chord, "thickness": thickness,
                                "twist_deg": twist[group["kind"]],
                                "sweep": min(length * .02, (radius - group["root_radius"]) * .15)
                                         if group["kind"] == "fan" else 0,
                                "count": group["blade_count"]}
            add(prefix + "_blades", "blade_row", blade_parameters, z, colors[group["kind"]])
            if group["kind"] in ("compressor", "turbine"):
                guide_parameters = {**blade_parameters, "chord": chord * .65,
                                    "thickness": thickness * .8, "twist_deg": -twist[group["kind"]],
                                    "count": min(64, group["blade_count"] + 4)}
                guide_z = max(chord * .55, z - pitch * .27)
                add(prefix + "_guide", "blade_row", guide_parameters, guide_z, colors["guide"])

    if first_rotor and first_rotor[0] > .2:
        add("inlet_spinner", "cone", {"radius_bottom": 0, "radius_top": first_rotor[1] * .95,
                                       "height": first_rotor[0]}, color=(.7, .75, .8, 1))
    if last_rotor and length - last_rotor[0] > .5:
        add("outlet_centerbody", "cone", {"radius_bottom": last_rotor[1] * .8,
                                          "radius_top": shaft * .3,
                                          "height": (length - last_rotor[0]) * .85},
            last_rotor[0] + (length - last_rotor[0]) * .15, color=(.65, .65, .66, 1))
    compressors = [g for g in groups if g["kind"] == "compressor"]
    turbines = [g for g in groups if g["kind"] == "turbine"]
    if recipe["model_kind"] == "turbofan" and compressors and turbines:
        start = max(g["end_z"] for g in compressors) + length * .04
        end = min(g["start_z"] for g in turbines) - length * .04
        if end - start > wall * 2:
            for name, radius in [("combustor_outer_wall", d["core_radius"] * .9),
                                 ("combustor_inner_wall", max(shaft * 1.3, d["core_radius"] * .43))]:
                thickness = min(wall * .6, radius * .05)
                add(name, "revolve", {"profile": [[radius - thickness, 0], [radius, 0],
                    [radius, end - start], [radius - thickness, end - start]], "angle": 240}, start,
                    color=(.83, .38, .17, 1))

    assumptions = recipe["assumptions"] + [
        f"Procedural axial assembly tool v1; source recipe SHA256 {digest}.",
        "The caller supplies machine category, global dimensions, stage counts, axial intervals, radii and blade counts; the compiler expands only those groups.",
        "External cover is a straight radial taper between supplied front/rear radii. Both covers have a 120-degree cutaway for visibility.",
        "Blade chord is min(45% radial span, 8% total length, 45% stage pitch); thickness is 7% chord. Centers at the axial ends are padded inward by 55% chord. Twist and sweep are illustrative tool defaults, not inferred aerodynamic design.",
        "Compressor and turbine groups receive one illustrative guide row per rotor, with opposite twist and four additional blades (capped at 64). These guide rows are procedural assumptions.",
        "Hubs, shaft axial span, inlet spinner, outlet centerbody and core cover extents are procedurally inferred proportions. No unseen dimensions are measured from an image by this compiler.",
        "A turbofan with separated compressor and turbine groups receives two illustrative annular combustor walls in the gap. Other machine categories do not receive these walls.",
        "This is a conceptual assembly. Bearings, cooling, seals, true blade airfoils, assembly interference, tolerances, loads, fluid performance and manufacturing suitability are not verified.",
    ]
    return validate_cad({"name": recipe["name"], "units": "mm", "assumptions": assumptions, "parts": parts})


def export_axial_recipe(recipe: dict, output_dir: str | Path) -> dict[str, str]:
    """Export the expanded CAD and save its compact source recipe and tool receipt."""
    from .cad import export_cad
    recipe = validate_axial_recipe(recipe)
    cad = compile_axial_recipe(recipe)
    files = export_cad(cad, output_dir)
    folder = Path(files["model_json"]).parent
    source_path = folder / "axial-recipe.json"
    source_payload = _recipe_bytes(recipe)
    if source_path.exists() and source_path.read_bytes() != source_payload:
        raise ValueError("Existing axial recipe does not match the CAD snapshot")
    source_path.write_bytes(source_payload)
    receipt_path = folder / "axial-tool-receipt.json"
    receipt = {"tool": "parametric-axial-assembly", "tool_version": 1,
               "recipe_sha256": hashlib.sha256(source_payload).hexdigest(),
               "model_kind": recipe["model_kind"], "stage_groups": len(recipe["stage_groups"]),
               "specified_rotor_or_guide_stages": sum(g["stage_count"] for g in recipe["stage_groups"]),
               "feature_count": len(cad["parts"]),
               "expanded_solids": sum(p["parameters"].get("count", 1) for p in cad["parts"]),
               "recipe_origin": "provided-by-caller; model inference evidence must be recorded separately",
               "procedural_defaults_disclosed": True, "weights_updated": False,
               "engineering_design_verified": False}
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**files, "recipe_json": str(source_path), "tool_receipt": str(receipt_path)}
