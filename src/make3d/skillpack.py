"""Load the actual, bounded aeroengine skill files into local-model requests.

Skills are versioned prompt resources, not executable plug-ins or trained model
weights. Their digest describes the exact selected prompt, independent of the
checkout's physical path. No image, user history, or network access is needed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any


IMAGE_KINDS = ("orthographic_section", "rendered_cutaway", "exterior_photo", "unknown")
IMAGE_KIND_ALIASES = {"perspective_cutaway": "rendered_cutaway", "line_section": "orthographic_section"}
MAX_PROMPT_CHARS = 3000
_ID = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n(.*)\Z", re.DOTALL)


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _skill_root(skills_dir: str | Path | None = None) -> Path:
    if skills_dir is not None:
        candidates = [Path(skills_dir)]
    elif os.environ.get("MAKE3D_SKILLS_DIR"):
        candidates = [Path(os.environ["MAKE3D_SKILLS_DIR"])]
    else:
        candidates = []
        if os.environ.get("MAKE3D_HOME"):
            candidates.append(Path(os.environ["MAKE3D_HOME"]) / "release" / "skills")
        candidates += [Path(__file__).resolve().parents[2] / "skills",
                       Path(sys.prefix) / "share" / "make3d" / "skills"]
    for candidate in candidates:
        if (candidate / "catalog.json").is_file():
            return candidate.resolve()
    raise FileNotFoundError("Engine skill pack is missing. Set MAKE3D_SKILLS_DIR to its catalog directory.")


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _catalog(root: Path) -> dict:
    value = _read_json(root / "catalog.json")
    if value.get("schema_version") != 1 or value.get("image_kinds") != list(IMAGE_KINDS):
        raise ValueError("Unsupported engine skill catalog schema or image kinds")
    ids = value.get("skill_ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 12
            or any(not isinstance(i, str) or not _ID.fullmatch(i) or len(i) > 63 for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("Skill catalog requires distinct, bounded skill identifiers")
    limits = value.get("limitations")
    if (not isinstance(limits, list) or not limits or len(limits) > 8
            or any(not isinstance(i, str) or not i.strip() or len(i) > 300 for i in limits)):
        raise ValueError("Skill catalog requires short explicit limitations")
    if not isinstance(value.get("version"), str) or not re.fullmatch(r"\d+\.\d+\.\d+", value["version"]):
        raise ValueError("Skill catalog requires a semantic version")
    return value


def _read_skill(root: Path, identifier: str) -> tuple[dict, str]:
    folder = (root / identifier).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("Skill folders must remain inside the skill pack")
    manifest = _read_json(folder / "manifest.json")
    required = {"id", "version", "role", "image_kinds", "prompt_file"}
    if set(manifest) != required or manifest["id"] != identifier:
        raise ValueError(f"Invalid manifest for {identifier}")
    if not isinstance(manifest["version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"]):
        raise ValueError("Skill manifests require semantic versions")
    if not isinstance(manifest["role"], str) or not _ID.fullmatch(manifest["role"]) or len(manifest["role"]) > 80:
        raise ValueError("Skill manifests require a short support role")
    kinds = manifest["image_kinds"]
    if (not isinstance(kinds, list) or not kinds
            or any(not isinstance(kind, str) or kind not in IMAGE_KINDS for kind in kinds)
            or len(set(kinds)) != len(kinds)):
        raise ValueError("Invalid skill image applicability")
    # The supported resource is data in SKILL.md, never a supplied executable path.
    if manifest["prompt_file"] != "SKILL.md":
        raise ValueError("Engine prompts must be sourced from SKILL.md")
    prompt_path = (folder / manifest["prompt_file"]).resolve()
    if not prompt_path.is_relative_to(root):
        raise ValueError("Skill prompt paths must remain inside the skill pack")
    content = prompt_path.read_text(encoding="utf-8-sig")
    match = _FRONTMATTER.fullmatch(content)
    if not match:
        raise ValueError(f"Invalid SKILL.md frontmatter for {identifier}")
    header, body = match.groups()
    name = re.search(r"(?m)^name:\s*([a-z0-9-]+)\s*$", header)
    description = re.search(r"(?m)^description:\s*(.+?)\s*$", header)
    if not name or name.group(1) != identifier or not description:
        raise ValueError("Skill frontmatter must name its manifest and provide a description")
    body = body.strip()
    if not 40 <= len(body) <= 1000:
        raise ValueError("Engine skill prompt bodies must be concise nonempty instructions")
    metadata = {**manifest, "description": description.group(1),
                "sha256": _sha(body.encode("utf-8")),
                "manifest_sha256": _sha(_json_bytes(manifest))}
    return metadata, body


def list_engine_skills(*, skills_dir: str | Path | None = None) -> list[dict]:
    """Return safe public metadata for the installed skill catalog, without paths."""
    root = _skill_root(skills_dir)
    catalog = _catalog(root)
    return [_read_skill(root, identifier)[0] for identifier in catalog["skill_ids"]]


def load_engine_skills(image_kind: str, *, skills_dir: str | Path | None = None) -> dict:
    """Select, load and hash the exact bounded skill context for a local call.

    ``unknown`` includes the conditional recognition rules so the first call
    can classify and inventory an image. It does not authorize measurement.
    The caller must still verify clean-section prerequisites before using an
    image profile extractor. Aliases retain the same canonical prompt/hash.
    """
    if not isinstance(image_kind, str):
        raise ValueError("Engine image kind must be a supported string")
    image_kind = IMAGE_KIND_ALIASES.get(image_kind, image_kind)
    if image_kind not in IMAGE_KINDS:
        raise ValueError("Unsupported engine image kind")
    root = _skill_root(skills_dir)
    catalog = _catalog(root)
    selected, bodies = [], []
    for identifier in catalog["skill_ids"]:
        metadata, body = _read_skill(root, identifier)
        if image_kind in metadata["image_kinds"]:
            selected.append(metadata)
            bodies.append(f"[{identifier}]\n{body}")
    if not selected:
        raise ValueError("No engine skills apply to this image kind")
    prompt = f"ENGINE_SKILLS {catalog['version']} input={image_kind}\n" + "\n".join(bodies)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError("Engine skill context exceeds its bounded local-model prompt budget")
    limits = list(catalog["limitations"])
    limits.append("Horizontal bilateral contour measurement requires a verified clean orthographic section; perspective and unknown images do not qualify.")
    return {"version": catalog["version"], "image_kind": image_kind,
            "skill_ids": [skill["id"] for skill in selected], "prompt": prompt,
            "sha256": _sha(prompt.encode("utf-8")),
            "pack_sha256": _sha(_json_bytes({"catalog": catalog, "skills": selected})),
            "limitations": limits, "skills": selected,
            "prompt_characters": len(prompt)}
