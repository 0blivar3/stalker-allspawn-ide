# SpawnForge

SpawnForge is an early, profile-driven desktop workbench for inspecting S.T.A.L.K.E.R. spawn data. The first milestone establishes project structure and extension points; it does **not** parse or write binary `all.spawn` files.

## Current scope

- Python 3.10+ and PySide6 desktop shell.
- Text/LTX import that indexes section headers and simple `key = value` lines. The original source is retained and round-trips unchanged, including syntax the indexer does not understand.
- Adapter identities for Shadow of Chernobyl, Clear Sky, Call of Pripyat, Call of Chernobyl, Anomaly, and custom X-Ray projects. These are extension descriptors, not claims of game-specific validation.
- Mod profiles with explicit parent inheritance and child overrides.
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
