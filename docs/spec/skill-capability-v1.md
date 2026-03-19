# Letta Skill Capability — specification v1

**Status:** Phase 1 (Level A) — convention only. Letta Server does **not** ingest or execute this document; clients (e.g. Letta Code) may read it after `SKILL.md`.

**Normative schema:** [`schemas/skill-capability-v1.schema.json`](schemas/skill-capability-v1.schema.json)

---

## 1. Purpose

A **capability** sidecar describes a **verified, repeatable workflow** (commands, inputs/outputs, preconditions) in machine-readable form. It complements `SKILL.md` prose; it is **not** a registered Tool/MCP endpoint.

---

## 2. Discovery algorithm

Given a skill directory `D` (e.g. `.skills/my-skill/` or `skills/my-skill/` in an agent git repo) and the raw contents of `D/SKILL.md`:

1. **Parse** the YAML frontmatter of `SKILL.md` (opening `---` … closing `---`).
2. If frontmatter contains **`letta_capability_ref`** (string): treat it as a path **relative to `D`**. If that file exists, it is the capability document. Stop.
3. Otherwise, in order, probe these paths under `D` until one exists:
   - `skill.capability.yaml`
   - `capability.yaml`
   - `capability.json`
4. If none exist, the skill has **no** capability sidecar.

Implementations MUST NOT require a sidecar. Implementations SHOULD log and continue if a referenced file is missing.

---

## 3. Document format

- YAML or JSON object matching **skill-capability-v1** schema.
- **`kind`** MUST be the string `capability`.
- Optional **`$schema`**: URI or relative path to a JSON Schema for editors and CI (recommended).

### 3.1 `entrypoint`

- **`type`:** `shell` (only value in v1).
- **`path`:** Single string passed to the user/agent shell (e.g. `uv run alembic upgrade head`). **Letta Server does not run this.**
- **`working_directory`:** `repository_root` (default) or `skill_directory` — semantic hint for resolving relative paths in docs/tooling.

---

## 4. Agent / client loading order (recommended)

1. Skill index (`skills` memory block or equivalent listing).
2. Full `SKILL.md` for the chosen skill.
3. Capability document **if discovered** (section 2).
4. Other files under the skill directory **as needed** (e.g. `references/`).

---

## 5. Example

See `.skills/db-migrations-schema-changes/skill.capability.yaml` in this repository.

---

## 6. Versioning

- **Schema file** `skill-capability-v1.schema.json` is versioned in git; breaking changes should ship as `skill-capability-v2.schema.json` (future).
- Document **`version`** field (optional integer) is for authors’ own revision tracking.
