"""Loss-minimizing reader for the textual LTX section/key-value representation.

This is deliberately not a binary all.spawn parser or a complete LTX evaluator.
The original text is retained verbatim so unknown syntax survives a round trip.
"""

from dataclasses import dataclass
import re

_SECTION = re.compile(r"^\s*\[([^\]]+)\]")
_KEY = re.compile(r"^\s*([^=;]+?)\s*=\s*(.*?)\s*$")
UNASSIGNED_OBJECT_ID = 65535


@dataclass(frozen=True)
class LtxEntry:
    key: str
    value: str
    line: int


@dataclass(frozen=True)
class LtxSection:
    name: str
    line: int
    entries: tuple[LtxEntry, ...]


@dataclass(frozen=True)
class SpawnDocument:
    source_text: str
    sections: tuple[LtxSection, ...]

    @property
    def entry_count(self) -> int:
        return sum(len(section.entries) for section in self.sections)


def parse_ltx(text: str) -> SpawnDocument:
    """Index section headers and simple assignments without rewriting input."""
    sections: list[tuple[str, int, list[LtxEntry]]] = []
    current: tuple[str, int, list[LtxEntry]] | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        section_match = _SECTION.match(line)
        if section_match:
            current = (section_match.group(1).strip(), number, [])
            sections.append(current)
            continue
        if current is None:
            continue
        entry_match = _KEY.match(line)
        if entry_match:
            current[2].append(LtxEntry(entry_match.group(1).strip(), entry_match.group(2), number))
    return SpawnDocument(text, tuple(LtxSection(name, line, tuple(entries)) for name, line, entries in sections))


def max_numeric_id(document: SpawnDocument) -> int | None:
    """Return the greatest simple decimal ``id = N`` value in a document."""
    values: list[int] = []
    for section in document.sections:
        for entry in section.entries:
            if entry.key.casefold() != "id":
                continue
            match = re.fullmatch(r"\s*(\d+)\s*(?:;.*)?", entry.value)
            if match:
                value = int(match.group(1))
                if value != UNASSIGNED_OBJECT_ID:
                    values.append(value)
    return max(values, default=None)


def serialize_ltx(document: SpawnDocument) -> str:
    """Return the untouched source representation, including unknown syntax."""
    return document.source_text
