"""Validate skill capability discovery and JSON Schema (Phase 1)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_skill_capability_discovery():
    """Load letta/skill_capability_discovery.py without importing letta/__init__ (heavy deps)."""
    path = REPO_ROOT / "letta" / "skill_capability_discovery.py"
    spec = importlib.util.spec_from_file_location("_skill_capability_discovery", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_scd = _load_skill_capability_discovery()
LETTA_CAPABILITY_REF_KEY = _scd.LETTA_CAPABILITY_REF_KEY
WELL_KNOWN_CAPABILITY_FILENAMES = _scd.WELL_KNOWN_CAPABILITY_FILENAMES
load_capability_document = _scd.load_capability_document
resolve_capability_sidecar_path = _scd.resolve_capability_sidecar_path
split_skill_md_frontmatter = _scd.split_skill_md_frontmatter
SCHEMA_PATH = REPO_ROOT / "docs/spec/schemas/skill-capability-v1.schema.json"
SKILLS_DIR = REPO_ROOT / ".skills"


@pytest.fixture(scope="module")
def capability_schema() -> dict:
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def capability_validator(capability_schema: dict) -> Draft202012Validator:
    Draft202012Validator.check_schema(capability_schema)
    return Draft202012Validator(capability_schema)


def test_split_skill_md_frontmatter_parses_ref():
    raw = "---\nletta_capability_ref: foo.yaml\n---\n# Body\n"
    front, body = split_skill_md_frontmatter(raw)
    assert front.get("letta_capability_ref") == "foo.yaml"
    assert body.startswith("# Body")


def test_resolve_capability_prefers_letta_capability_ref(tmp_path: Path):
    skill = tmp_path / "s"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        f"---\n{LETTA_CAPABILITY_REF_KEY}: custom.yaml\n---\n",
        encoding="utf-8",
    )
    (skill / "custom.yaml").write_text("kind: capability\n", encoding="utf-8")
    (skill / WELL_KNOWN_CAPABILITY_FILENAMES[0]).write_text("kind: capability\n", encoding="utf-8")

    found = resolve_capability_sidecar_path(skill, (skill / "SKILL.md").read_text(encoding="utf-8"))
    assert found == (skill / "custom.yaml").resolve()


def test_resolve_capability_well_known_fallback(tmp_path: Path):
    skill = tmp_path / "s"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# no frontmatter\n", encoding="utf-8")
    well = skill / WELL_KNOWN_CAPABILITY_FILENAMES[0]
    well.write_text("kind: capability\n", encoding="utf-8")

    found = resolve_capability_sidecar_path(skill, (skill / "SKILL.md").read_text(encoding="utf-8"))
    assert found == well.resolve()


def test_resolve_capability_rejects_path_traversal(tmp_path: Path):
    skill = tmp_path / "s"
    skill.mkdir()
    outside = tmp_path / "evil.yaml"
    outside.write_text("x", encoding="utf-8")
    (skill / "SKILL.md").write_text(
        f"---\n{LETTA_CAPABILITY_REF_KEY}: ../evil.yaml\n---\n",
        encoding="utf-8",
    )
    assert resolve_capability_sidecar_path(skill, (skill / "SKILL.md").read_text(encoding="utf-8")) is None


def test_db_migrations_example_validates(capability_validator: Draft202012Validator):
    skill_dir = SKILLS_DIR / "db-migrations-schema-changes"
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    cap_path = resolve_capability_sidecar_path(skill_dir, skill_md)
    assert cap_path is not None
    data = load_capability_document(cap_path)
    capability_validator.validate(data)


def test_all_dot_skills_sidecars_validate(capability_validator: Draft202012Validator):
    """Every skill under .skills/ with a discovered sidecar must match v1 schema."""
    for skill_dir in sorted(SKILLS_DIR.iterdir()):
        if not skill_dir.is_dir():
            continue
        sm = skill_dir / "SKILL.md"
        if not sm.is_file():
            continue
        cap_path = resolve_capability_sidecar_path(skill_dir, sm.read_text(encoding="utf-8"))
        if cap_path is None:
            continue
        data = load_capability_document(cap_path)
        capability_validator.validate(data)


def test_schema_json_is_parseable_yaml_compatible_example(capability_validator: Draft202012Validator):
    """Sanity: minimal synthetic document passes schema."""
    doc = {
        "kind": "capability",
        "name": "test",
        "summary": "test summary",
        "entrypoint": {"type": "shell", "path": "echo ok"},
    }
    capability_validator.validate(doc)
