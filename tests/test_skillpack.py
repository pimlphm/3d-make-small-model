"""Versioned skill files actually reach bounded local-model request context."""
import hashlib
import json
from pathlib import Path
import shutil
import tomllib

import pytest

from make3d.skillpack import MAX_PROMPT_CHARS, list_engine_skills, load_engine_skills


SOURCE = Path(__file__).resolve().parents[1] / "skills"


@pytest.fixture
def pack(tmp_path):
    target = tmp_path / "skills"
    shutil.copytree(SOURCE, target)
    return target


def mutate_json(path, mutate):
    value = json.loads(path.read_text(encoding="utf-8"))
    mutate(value)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_actual_skill_documents_are_selected_into_request_context():
    bundle = load_engine_skills("rendered_cutaway", skills_dir=SOURCE)
    catalog = list_engine_skills(skills_dir=SOURCE)
    assert len(bundle["skill_ids"]) == len(catalog) == 8
    assert bundle["skill_ids"] == [entry["id"] for entry in catalog]
    for entry in catalog:
        document = (SOURCE / entry["id"] / entry["prompt_file"]).read_text(encoding="utf-8")
        body = document.split("---", 2)[2].strip()
        assert body in bundle["prompt"]
        assert entry["sha256"] == hashlib.sha256(body.encode()).hexdigest()
    assert bundle["sha256"] == hashlib.sha256(bundle["prompt"].encode()).hexdigest()
    assert bundle["prompt_characters"] == len(bundle["prompt"]) <= MAX_PROMPT_CHARS
    assert bundle["limitations"]


@pytest.mark.parametrize("kind", ["unknown", "rendered_cutaway", "orthographic_section", "exterior_photo"])
def test_each_route_honors_manifest_applicability_and_local_context_budget(kind):
    bundle = load_engine_skills(kind, skills_dir=SOURCE)
    applicable = [s["id"] for s in list_engine_skills(skills_dir=SOURCE) if kind in s["image_kinds"]]
    assert bundle["image_kind"] == kind
    assert bundle["skill_ids"] == applicable
    assert 1000 < len(bundle["prompt"]) <= 3000
    assert all(kind in skill["image_kinds"] for skill in bundle["skills"])


def test_exterior_does_not_load_hidden_topology_or_axial_measurement_skill():
    exterior = load_engine_skills("exterior_photo", skills_dir=SOURCE)
    interior = load_engine_skills("rendered_cutaway", skills_dir=SOURCE)
    assert len(exterior["skill_ids"]) == 6
    assert set(exterior["skill_ids"]) < set(interior["skill_ids"])
    assert "aero-assembly-topology" not in exterior["skill_ids"]
    assert "aero-meridional-layout" not in exterior["skill_ids"]


@pytest.mark.parametrize("alias,canonical", [("perspective_cutaway", "rendered_cutaway"),
                                             ("line_section", "orthographic_section")])
def test_aliases_have_identical_canonical_prompt_and_provenance(alias, canonical):
    assert load_engine_skills(alias, skills_dir=SOURCE) == load_engine_skills(canonical, skills_dir=SOURCE)


def test_editing_an_actual_skill_changes_next_request_context_and_hash(pack):
    before = load_engine_skills("unknown", skills_dir=pack)
    path = pack / before["skill_ids"][0] / "SKILL.md"
    addition = "\nRequire an explicitly reviewed axis before any subsequent image measurement.\n"
    path.write_text(path.read_text(encoding="utf-8") + addition, encoding="utf-8")
    after = load_engine_skills("unknown", skills_dir=pack)
    assert addition.strip() in after["prompt"]
    assert before["sha256"] != after["sha256"]
    assert before["pack_sha256"] != after["pack_sha256"]
    assert before["skills"][0]["sha256"] != after["skills"][0]["sha256"]


def test_manifest_versions_are_audited_separately_from_prompt_content(pack):
    before = load_engine_skills("unknown", skills_dir=pack)
    mutate_json(pack / before["skill_ids"][0] / "manifest.json", lambda value: value.update(version="1.0.1"))
    after = load_engine_skills("unknown", skills_dir=pack)
    assert before["sha256"] == after["sha256"]
    assert before["pack_sha256"] != after["pack_sha256"]
    assert after["skills"][0]["version"] == "1.0.1"


def test_context_overflow_fails_instead_of_silently_dropping_tail_skills(pack):
    path = pack / "aero-image-routing" / "SKILL.md"
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n" + "This additional rule is not a geometry measurement. " * 11)
    with pytest.raises(ValueError, match="prompt budget"):
        load_engine_skills("unknown", skills_dir=pack)


@pytest.mark.parametrize("kind", [None, True, 4, [], "front-photo", "../../other"])
def test_unrecognized_input_kind_is_not_silently_treated_as_a_measurable_section(kind):
    with pytest.raises(ValueError, match="image kind"):
        load_engine_skills(kind, skills_dir=SOURCE)


@pytest.mark.parametrize("update", [
    {"prompt_file": "../../other.txt"},
    {"prompt_file": "worker.py"},
    {"image_kinds": ["orthographic_section", ["nested"]]},
    {"image_kinds": ["unknown", "unknown"]},
    {"version": "latest"},
    {"role": "arbitrary script"},
])
def test_malformed_manifest_or_executable_paths_are_rejected(pack, update):
    path = pack / "aero-image-routing" / "manifest.json"
    mutate_json(path, lambda value: value.update(update))
    with pytest.raises(ValueError):
        load_engine_skills("unknown", skills_dir=pack)


def test_manifest_and_skill_frontmatter_must_identify_same_resource(pack):
    path = pack / "aero-image-routing" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8").replace("name: aero-image-routing", "name: unrelated"), encoding="utf-8")
    with pytest.raises(ValueError, match="frontmatter"):
        load_engine_skills("unknown", skills_dir=pack)


def test_duplicate_catalog_resource_cannot_be_counted_as_two_skills(pack):
    mutate_json(pack / "catalog.json", lambda value: value["skill_ids"].append(value["skill_ids"][0]))
    with pytest.raises(ValueError, match="distinct"):
        list_engine_skills(skills_dir=pack)


def test_explicit_missing_pack_does_not_fall_back_to_a_different_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("MAKE3D_SKILLS_DIR", str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError, match="MAKE3D_SKILLS_DIR"):
        load_engine_skills("unknown")


def test_storage_location_does_not_change_prompt_or_public_hashes(pack):
    assert load_engine_skills("unknown", skills_dir=pack) == load_engine_skills("unknown", skills_dir=SOURCE)


def test_distribution_data_keeps_every_registered_skill_and_reference_at_loader_paths():
    # A checkout can work while a wheel silently omits its editable skill data.
    # Check resource coverage and installed hierarchy whenever the catalog grows.
    project = SOURCE.parent
    config = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    data_files = config["tool"]["setuptools"]["data-files"]
    installed = {}
    for folder, patterns in data_files.items():
        for pattern in patterns:
            for path in project.glob(pattern):
                if path.is_file():
                    installed[(Path(folder) / path.name).as_posix()] = path
    catalog = json.loads((SOURCE / "catalog.json").read_text(encoding="utf-8"))
    required = ["catalog.json", catalog["reference"]]
    for identifier in catalog["skill_ids"]:
        manifest = json.loads((SOURCE / identifier / "manifest.json").read_text(encoding="utf-8"))
        required.extend([identifier + "/manifest.json", identifier + "/" + manifest["prompt_file"]])
    for relative in required:
        assert installed["share/make3d/skills/" + relative].resolve() == (SOURCE / relative).resolve()
