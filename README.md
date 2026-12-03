# SpawnForge

SpawnForge is an early, profile-driven desktop workbench for inspecting S.T.A.L.K.E.R. spawn data. The first milestone establishes project structure and extension points; it does **not** parse or write binary `all.spawn` files.

## Current scope

- Python 3.10+ and PySide6 desktop shell.
- Text/LTX editing with a live section/field outline and diagnostics. Unknown lines remain in the editable source; saves retain UTF-8 BOM, detected line endings, and legacy Windows-1251 text where applicable.
- Adapter identities for Shadow of Chernobyl, Clear Sky, Call of Pripyat, Call of Chernobyl, Anomaly, and custom X-Ray projects. These are extension descriptors, not claims of game-specific validation.
- Mod profiles with explicit parent inheritance and child overrides.
- JSON profile import/export from the desktop UI, including inherited validation rules.
- A neutral section-backed object model that keeps ordered and duplicate properties, plus a schema-driven validator for required fields, value types, and identities.
- `SpawnBackend` protocol as the integration point for Universal ACDC or another binary conversion tool. No backend is bundled or simulated.

## Run

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
python -m pip install -e '.[dev]'
spawnforge
```

Alternatively: `python -m spawnforge.app`.

To run the tests: `pytest`.

## Architecture

`spawnforge.core` contains game-independent document models, text parsing, profile resolution, and protocols. `spawnforge.adapters` contains stable game/mod adapter identities; game-specific behavior can be added behind the core interfaces. `spawnforge.ui` is a thin PySide6 shell and uses the core text reader. Binary conversion belongs behind `SpawnBackend`, keeping external tool discovery/process handling out of the domain model.

The text reader is intentionally conservative: it indexes only sections and simple assignments. It does not evaluate LTX includes, inheritance syntax, macros, or game-specific object schemas. The core validation engine applies only rules an adapter explicitly supplies; built-in adapter descriptors currently make no unsupported claims about game-specific fields. Unknown content is retained in the source text and in the neutral ordered-property model.

## User profiles

Use **Profiles → Load profile JSON…** to add profiles, or **Profiles → Save profiles as JSON…** to export the current registry. A profile may extend a built-in profile or another profile in the same file. Child field rules replace inherited rules with the same key; other parent rules and settings are inherited. Invalid files are rejected as a whole, with a message identifying the invalid value or missing parent.

Open a text/LTX document from **File → Open** or press `Ctrl+O`. Edits update the section outline and diagnostics as you type. Use `Ctrl+S` to save and `Ctrl+Shift+S` to choose another path. The editor retains unrecognized lines as text; it does not yet interpret or validate their game-specific meaning. Edited files use the detected dominant line ending, and the original UTF-8 BOM or CP1251 encoding is kept when saving.

```json
{
  "profiles": [
    {
      "profile_id": "my-anomaly",
      "display_name": "My Anomaly setup",
      "adapter_id": "anomaly",
      "parent_id": "anomaly",
      "settings": {"source": "local mod setup"},
      "schema": {
        "identity_field": "id",
        "fields": [
          {"key": "id", "required": true, "kind": "integer"},
          {"key": "position", "required": true, "kind": "vector3"}
        ]
      }
    }
  ]
}
```

Supported field kinds are `text`, `integer`, `number`, and `vector3`. `required` checks that a key exists; `non_empty` rejects a blank value. This example demonstrates configuration syntax only and does not assert that these are the correct fields for a particular Anomaly release.

## Next milestones

1. Define an explicit, validated interchange schema for objects and references.
2. Add backend discovery and a real Universal ACDC adapter with user-configured executable paths and integration fixtures.
3. Add game-specific profile data and validators from real, redistributable examples.
4. Expand editing UI only when the import/export model can preserve unsupported fields safely.

## Development

```bash
python -m pip install -e '.[dev]'
pytest
```
