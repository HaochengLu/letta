"""Discover optional skill capability sidecars (Phase 1 / Level A).

Specification: docs/spec/skill-capability-v1.md
This module does not execute entrypoints and does not sync to Postgres.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

# Ordered fallback filenames relative to the skill directory (spec §2).
WELL_KNOWN_CAPABILITY_FILENAMES: tuple[str, ...] = (
    "skill.capability.yaml",
    "capability.yaml",
    "capability.json",
)

# Frontmatter key pointing to a capability file relative to the skill directory (spec §2).
LETTA_CAPABILITY_REF_KEY = "letta_capability_ref"


def split_skill_md_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Split SKILL.md into (frontmatter_dict, body). Malformed frontmatter -> ({}, raw)."""
    if not raw.startswith("---\n"):
        return {}, raw

    end_idx = raw.find("\n---\n", 4)
    if end_idx == -1:
        return {}, raw

    yaml_str = raw[4:end_idx]
    body = raw[end_idx + 5 :]

    try:
        front = yaml.safe_load(yaml_str) or {}
    except yaml.YAMLError:
        return {}, raw

    if not isinstance(front, dict):
        return {}, raw

    return front, body


def resolve_capability_sidecar_path(skill_dir: Path, skill_md_text: str) -> Path | None:
    """Return the path to the capability document, or None if absent.

    skill_dir: directory containing SKILL.md
    skill_md_text: raw SKILL.md contents
    """
    skill_dir = skill_dir.resolve()
    front, _ = split_skill_md_frontmatter(skill_md_text)

    ref = front.get(LETTA_CAPABILITY_REF_KEY)
    if isinstance(ref, str) and ref.strip():
        candidate = (skill_dir / ref.strip()).resolve()
        try:
            candidate.relative_to(skill_dir)
        except ValueError:
            return None
        if candidate.is_file():
            return candidate
        return None

    for name in WELL_KNOWN_CAPABILITY_FILENAMES:
        p = skill_dir / name
        if p.is_file():
            return p.resolve()

    return None


def load_capability_document(path: Path) -> dict[str, Any]:
    """Load YAML or JSON capability file into a dict."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        data = yaml.safe_load(text) or {}

    if not isinstance(data, dict):
        raise ValueError(f"Capability file must be a mapping: {path}")
    return data
