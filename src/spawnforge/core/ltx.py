"""Loss-minimizing reader for the textual LTX section/key-value representation.

This is deliberately not a binary all.spawn parser or a complete LTX evaluator.
The original text is retained verbatim so unknown syntax survives a round trip.
"""

from dataclasses import dataclass
import re

_SECTION = re.compile(r"^\s*\[([^\]]+)\]")
_KEY = re.compile(r"^\s*([^=;]+?)\s*=\s*(.*?)\s*$")
_NUMERIC_SECTION_ID = re.compile(r"\d+")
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

    @property
    def numeric_id(self) -> int | None:
        """Return the object ID when the section header is a decimal number."""
        value = self.name.strip()
        if _NUMERIC_SECTION_ID.fullmatch(value):
            return int(value, 10)
        return None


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
    """Return the greatest object ID from numeric section headers or id fields.

    A numeric all.spawn section header is authoritative. For ordinary named
    LTX sections, fall back to a decimal id = N property.
    """
    values: list[int] = []
    for section in document.sections:
        header_id = section.numeric_id
        if header_id is not None:
            if header_id != UNASSIGNED_OBJECT_ID:
                values.append(header_id)
            continue
        for entry in section.entries:
            if entry.key.casefold() != "id":
                continue
            match = re.fullmatch(r"\s*(\d+)\s*(?:;.*)?", entry.value)
            if match:
                value = int(match.group(1))
                if value != UNASSIGNED_OBJECT_ID:
                    values.append(value)
            break
    return max(values, default=None)


def serialize_ltx(document: SpawnDocument) -> str:
    """Return the untouched source representation, including unknown syntax."""
    return document.source_text
