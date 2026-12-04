# SpawnForge

SpawnForge is an early, profile-driven desktop workbench for inspecting S.T.A.L.K.E.R. spawn data. The first milestone establishes project structure and extension points; it does **not** parse or write binary `all.spawn` files.

## Current scope

- Python 3.10+ and PySide6 desktop shell.
- Text/LTX editing with a live section/field outline and diagnostics. Unknown lines remain in the editable source; saves retain UTF-8 BOM, detected line endings, and legacy Windows-1251 text where applicable.
- Adapter identities for Shadow of Chernobyl, Clear Sky, Call of Pripyat, Call of Chernobyl, Anomaly, and custom X-Ray projects. These are extension descriptors, not claims of game-specific validation.
- Mod profiles with explicit parent inheritance and child overrides.
- JSON profile import/export from the desktop UI, including inherited validation rules.
- A neutral section-backed object model that keeps ordered and duplicate properties, plus a schema-driven validator for required fields, value types, and identities.
- Optional Universal ACDC integration for unpacking `all.spawn`/`level.spawn` into a text workspace and compiling that workspace back to a spawn file. ACDC itself is not bundled.
- A workspace browser that lists every LTX file emitted by ACDC; opening a different file keeps the workspace root available for compilation. The editor shows the greatest numeric `id` found across the workspace and suggests the next number (`max + 1`), including unsaved edits in open tabs. Repeated numeric IDs appear in Diagnostics with links to each location.
- An Objects and sections table with filters for ID/name/section/position and double-click navigation; a generic section template can be inserted and edited before saving.
- Workspace change review compares section records with the snapshot taken when the workspace was opened. A ZIP backup of the workspace, original spawn, and any previous output is created before compilation.
- Project paths and bookmarks are saved per workspace. Navigation has back/forward history. Optional link checks run only for reference fields explicitly listed in a profile schema, against the configured identity field.
- Multiple open LTX tabs with per-file unsaved markers, and case-insensitive line search across open documents.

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

Пошаговое руководство на русском: [docs/USAGE_RU.md](docs/USAGE_RU.md).

## Windows preview build

The GitHub Actions **Windows preview build** workflow creates two downloadable artifacts after changes are pushed to `main`: `SpawnForge-Setup-x64` (installer) and `SpawnForge-windows-x64` (portable ZIP). The workflow installs, launches, and uninstalls a clean copy before publishing. Universal ACDC is not bundled; configure its separate install from the app's Backend menu.

To build the same folder locally on Windows:

```powershell
python -m pip install -e ".[package]"
pyinstaller --clean --noconfirm --windowed --name SpawnForge --collect-all PySide6 --collect-all shiboken6 --paths src src/spawnforge/app.py
```

## Architecture

`spawnforge.core` contains game-independent document models, text parsing, profile resolution, and protocols. `spawnforge.adapters` contains stable game/mod adapter identities; game-specific behavior can be added behind the core interfaces. `spawnforge.ui` is a thin PySide6 shell and uses the core text reader. Binary conversion belongs behind `SpawnBackend`, keeping external tool discovery/process handling out of the domain model.

The text reader is intentionally conservative: it indexes only sections and simple assignments. It does not evaluate LTX includes, inheritance syntax, macros, or game-specific object schemas. The core validation engine applies only rules an adapter explicitly supplies; built-in adapter descriptors currently make no unsupported claims about game-specific fields. Unknown content is retained in the source text and in the neutral ordered-property model.

## User profiles

Use **Profiles → Load profile JSON…** to add profiles, or **Profiles → Save profiles as JSON…** to export the current registry. A profile may extend a built-in profile or another profile in the same file. Child field rules replace inherited rules with the same key; other parent rules and settings are inherited. A profile can set `schema.identity_field` and list scalar `schema.reference_fields` to check links across the workspace. SpawnForge does not infer which game fields contain references. Invalid files are rejected as a whole, with a message identifying the invalid value or missing parent.

Open a text/LTX document from **File → Open** or press `Ctrl+O`. Edits update the section outline and diagnostics as you type. LTX highlighting is visual aid only; the editor retains unrecognized lines as text and does not interpret game-specific meaning. Use `Ctrl+S` to save, `Ctrl+Shift+S` to save all changed tabs, and `Ctrl+Alt+S` for Save As. The original UTF-8 BOM or CP1251 encoding and detected dominant line ending are kept when saving. `Ctrl+G` jumps to a line.

## Universal ACDC

Install Universal ACDC separately, then choose **Backend → Configure Universal ACDC…** and select its executable or Perl script. **Backend → Decompile binary spawn…** creates a new workspace folder and opens its `all.ltx` (or `level_spawn.ltx`) in the editor. The **ACDC Workspace** panel lists all `.ltx` files in that folder; activate a file to open it in a tab. Sidecar files remain in the workspace and are included when compiling. You may optionally provide a folder containing `game.graph` and/or a mod `config/configs` folder for section scanning. **Backend → Compile ACDC workspace…** compiles the complete workspace to a new `.spawn` file. The tool runs outside the UI thread; failed imports discard their staging folder, and compilation writes to a temporary file before replacing the selected output after success.

Open several files at once; each tab tracks its own unsaved changes. Closing a changed tab or exiting asks whether to save, discard, or cancel. Use **File → Find in workspace…** (`Ctrl+Shift+F`) to search every `.ltx` file, including closed files; activate a result to jump to its line. The same panel can replace text case-insensitively across the workspace after showing the affected files and asking for confirmation. Replaced files open as unsaved tabs for review. Before compiling, SpawnForge lists changed workspace files and can save them all; compilation always uses files on disk. The suggested compiled spawn path is next to the workspace, since ACDC does not allow writing into the workspace folder. ACDC output and diagnostic messages are available in the success dialog's details.

The adapter follows Universal ACDC's documented `-d <spawn> -out <folder>` and `-compile <folder> -out <file>` commands. ACDC is external, so an installed copy is required for conversions. Automated tests exercise the process contract with a small test launcher. A user has also confirmed a SoC round trip loaded in-game and a Gauss gun added through the edited spawn appeared in the player's inventory; this is a successful check on one setup, not a compatibility claim for every game or mod.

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

1. Add safe editing for linked sidecar formats and explicit LTX include navigation.
2. Expand real-world checks across game versions and representative mods/tool configurations.
3. Keep the Windows installer and portable build stable, and document tested game/tool versions as users report them.

## Development

```bash
python -m pip install -e '.[dev]'
pytest
```
