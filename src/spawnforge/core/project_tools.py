"""Small, format-neutral helpers for browsing and backing up LTX workspaces."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import zipfile

from .ltx import SpawnDocument, parse_ltx


@dataclass(frozen=True)
class SectionRow:
    path: Path
    section: str
    line: int
    object_id: str
    name: str
    position: str


@dataclass(frozen=True)
class SectionChange:
    kind: str
    path: Path
    identity: str
    before_line: int | None
    after_line: int | None


def section_rows(path: Path, document: SpawnDocument) -> tuple[SectionRow, ...]:
    """Expose section records; numeric all.spawn headers are their object IDs."""
    rows = []
    for section in document.sections:
        fields: dict[str, str] = {}
        for entry in section.entries:
            fields.setdefault(entry.key.casefold(), entry.value)
        header_id = section.numeric_id
        object_id = str(header_id) if header_id is not None else fields.get("id", "")
        rows.append(SectionRow(
            path,
            section.name,
            section.line,
            object_id,
            fields.get("name", ""),
            fields.get("position", ""),
        ))
    return tuple(rows)


def index_workspace(root: Path, text_overrides: dict[Path, str] | None = None) -> tuple[SectionRow, ...]:
    overrides = {path.resolve(): text for path, text in (text_overrides or {}).items()}
    rows: list[SectionRow] = []
    for path in sorted(root.rglob("*.ltx"), key=lambda item: str(item).casefold()):
        resolved = path.resolve()
        try:
            text = overrides.get(resolved)
            if text is None:
                raw = resolved.read_bytes()
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw.decode("cp1251")
        except (OSError, UnicodeError):
            continue
        rows.extend(section_rows(resolved, parse_ltx(text)))
    return tuple(rows)


def _section_map(path: Path, text: str) -> dict[str, tuple[int, str]]:
    occurrences: dict[str, int] = {}
    lines = text.splitlines()
    sections = parse_ltx(text).sections
    result: dict[str, tuple[int, str]] = {}
    for index, section in enumerate(sections):
        values: dict[str, str] = {}
        for entry in section.entries:
            values.setdefault(entry.key.casefold(), entry.value)
        identity_value = str(section.numeric_id) if section.numeric_id is not None else values.get("id", "").strip()
        if not identity_value:
            occurrence = occurrences.get(section.name, 0) + 1
            occurrences[section.name] = occurrence
            identity = f"{section.name} #{occurrence}"
        else:
            base_identity = f"id {identity_value}"
            occurrence = occurrences.get(base_identity, 0) + 1
            occurrences[base_identity] = occurrence
            identity = f"{base_identity} #{occurrence}"
        start = section.line - 1
        end = sections[index + 1].line - 1 if index + 1 < len(sections) else len(lines)
        result[identity] = (section.line, "\n".join(lines[start:end]))
    return result


def compare_workspaces(baseline: dict[Path, str], current: dict[Path, str]) -> tuple[SectionChange, ...]:
    changes: list[SectionChange] = []
    for path in sorted(set(baseline) | set(current), key=lambda item: str(item).casefold()):
        before_text = baseline.get(path)
        after_text = current.get(path)
        before = _section_map(path, before_text) if before_text is not None else {}
        after = _section_map(path, after_text) if after_text is not None else {}
        for identity in sorted(before.keys() - after.keys()):
            changes.append(SectionChange("removed", path, identity, before[identity][0], None))
        for identity in sorted(after.keys() - before.keys()):
            changes.append(SectionChange("added", path, identity, None, after[identity][0]))
        for identity in sorted(before.keys() & after.keys()):
            if before[identity][1] != after[identity][1]:
                changes.append(SectionChange("changed", path, identity, before[identity][0], after[identity][0]))
    return tuple(changes)


def backup_workspace(root: Path, source_spawn: Path | None, output_spawn: Path) -> Path:
    """Create a timestamped archive before compilation; fail without hiding errors."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_dir = output_spawn.parent / "spawnforge-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    archive = backup_dir / f"{root.name}-{stamp}.zip"
    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(root.rglob("*"), key=lambda item: str(item).casefold()):
                if path.is_file():
                    bundle.write(path, Path("workspace") / path.relative_to(root))
            if source_spawn is not None and source_spawn.is_file():
                bundle.write(source_spawn, Path("source-spawn") / source_spawn.name)
            if output_spawn.is_file():
                bundle.write(output_spawn, Path("previous-output") / output_spawn.name)
    except OSError:
        archive.unlink(missing_ok=True)
        raise
    return archive
