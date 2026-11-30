"""Validated primitive scenes and reproducible GLB exports.

Position is the world-space center in metres. Scale is the primitive's full
axis-aligned size before translation. Color uses normalized RGBA channels.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

import numpy as np
import trimesh


MAX_OBJECTS = 32
PRIMITIVES = ("box", "sphere", "cylinder")
NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

SCENE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["objects"],
    "properties": {
        "objects": {
            "type": "array",
            "maxItems": MAX_OBJECTS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "type", "position", "scale", "color"],
                "properties": {
                    "name": {"type": "string", "pattern": NAME_PATTERN},
                    "type": {"type": "string", "enum": list(PRIMITIVES)},
                    "position": {
                        "type": "array", "minItems": 3, "maxItems": 3,
                        "items": {"type": "number", "minimum": -10, "maximum": 10},
                    },
                    "scale": {
                        "type": "array", "minItems": 3, "maxItems": 3,
                        "items": {"type": "number", "minimum": 0.05, "maximum": 5},
                    },
                    "color": {
                        "type": "array", "minItems": 4, "maxItems": 4,
                        "items": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                },
            },
        }
    },
}


def _vector(value: Any, length: int, low: float, high: float, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"{label} must contain {length} numbers")
    if any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in value):
        raise ValueError(f"{label} must contain real JSON numbers")
    converted = [float(item) for item in value]
    if any(not math.isfinite(item) or item < low or item > high for item in converted):
        raise ValueError(f"{label} values must be finite and between {low} and {high}")
    return converted


def validate_scene(scene: Any) -> dict:
    """Return a normalized independent copy or raise ValueError.

    A scene may be empty while it is being constructed. Exports require at
    least one object. Repeated names and undeclared fields are rejected.
    """
    if not isinstance(scene, dict) or set(scene) != {"objects"}:
        raise ValueError("A scene must contain exactly the objects field")
    objects = scene["objects"]
    if not isinstance(objects, list) or len(objects) > MAX_OBJECTS:
        raise ValueError(f"objects must be a list with at most {MAX_OBJECTS} entries")
    expected = {"name", "type", "position", "scale", "color"}
    result, names = [], set()
    for index, obj in enumerate(objects):
        if not isinstance(obj, dict) or set(obj) != expected:
            raise ValueError(f"Object {index} must contain exactly {sorted(expected)}")
        name = obj["name"]
        if not isinstance(name, str) or re.fullmatch(NAME_PATTERN, name) is None:
            raise ValueError(f"Invalid object name at index {index}")
        if name in names:
            raise ValueError(f"Duplicate object name {name}")
        names.add(name)
        if obj["type"] not in PRIMITIVES:
            raise ValueError(f"Unknown primitive type at index {index}")
        result.append({
            "name": name,
            "type": obj["type"],
            "position": _vector(obj["position"], 3, -10, 10, f"{name}.position"),
            "scale": _vector(obj["scale"], 3, 0.05, 5, f"{name}.scale"),
            "color": _vector(obj["color"], 4, 0, 1, f"{name}.color"),
        })
    return {"objects": result}


def build_scene(scene: dict) -> trimesh.Scene:
    """Construct independent meshes without interpreting executable model output."""
    validated = validate_scene(scene)
    result = trimesh.Scene()
    for obj in validated["objects"]:
        if obj["type"] == "box":
            mesh = trimesh.creation.box(extents=(1, 1, 1))
        elif obj["type"] == "sphere":
            mesh = trimesh.creation.icosphere(subdivisions=2, radius=0.5)
        else:
            mesh = trimesh.creation.cylinder(radius=0.5, height=1, sections=32)
        mesh.apply_scale(obj["scale"])
        rgba = np.rint(np.asarray(obj["color"]) * 255).astype(np.uint8)
        mesh.visual = trimesh.visual.TextureVisuals(
            material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=rgba,
                metallicFactor=0,
                roughnessFactor=0.7,
                alphaMode="BLEND" if obj["color"][3] < 1 else "OPAQUE",
            )
        )
        transform = np.eye(4)
        transform[:3, 3] = obj["position"]
        result.add_geometry(
            mesh, node_name=obj["name"], geom_name=obj["name"], transform=transform
        )
    return result


def export_scene(scene: dict, output_dir: str | Path, stem: str = "scene") -> dict[str, str]:
    """Commit JSON and GLB together in an immutable content-addressed directory.

    A temporary directory on the same filesystem is renamed after both files
    have been written. Concurrent identical exports reuse the complete snapshot.
    Existing snapshots are verified before their paths are returned.
    """
    if not isinstance(stem, str) or re.fullmatch(NAME_PATTERN, stem) is None:
        raise ValueError("stem must be an ASCII filename without separators")
    validated = validate_scene(scene)
    if not validated["objects"]:
        raise ValueError("An exported scene must contain at least one object")
    payload = json.dumps(validated, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    checksum = hashlib.sha256(payload).hexdigest()
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    snapshot = output / f"{stem}-{checksum[:16]}"
    json_path, glb_path = snapshot / "scene.json", snapshot / "scene.glb"
    if snapshot.exists():
        if not json_path.is_file() or not glb_path.is_file() or json_path.read_bytes() != payload:
            raise ValueError("An existing scene snapshot is incomplete or inconsistent")
        if glb_path.read_bytes()[:4] != b"glTF":
            raise ValueError("An existing GLB snapshot has an invalid header")
        return {"scene_json": str(json_path), "glb": str(glb_path)}

    glb = build_scene(validated).export(file_type="glb")
    staging = Path(tempfile.mkdtemp(prefix=f".{stem}-", dir=output))
    try:
        (staging / "scene.json").write_bytes(payload)
        (staging / "scene.glb").write_bytes(glb)
        try:
            staging.rename(snapshot)
        except OSError:
            if not snapshot.exists():
                raise
            # An identical writer may have committed after the existence check.
            if not json_path.is_file() or json_path.read_bytes() != payload:
                raise ValueError("Concurrent export produced an inconsistent snapshot")
            if not glb_path.is_file() or glb_path.read_bytes()[:4] != b"glTF":
                raise ValueError("Concurrent export produced an incomplete snapshot")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {"scene_json": str(json_path), "glb": str(glb_path)}
