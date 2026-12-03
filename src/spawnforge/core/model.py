"""Game-independent interchange objects derived from the text representation.

The model keeps properties as an ordered sequence rather than a dictionary:
unknown fields, their order, and even duplicate keys remain observable.
"""

from dataclasses import dataclass

from .ltx import SpawnDocument


@dataclass(frozen=True)
class SpawnProperty:
    key: str
    value: str
    line: int


@dataclass(frozen=True)
class SpawnObject:
    """A neutral section-backed object; adapters assign game-specific meaning."""

    section_name: str
    source_line: int
    properties: tuple[SpawnProperty, ...]

    def values_for(self, key: str) -> tuple[str, ...]:
        return tuple(prop.value for prop in self.properties if prop.key == key)


def objects_from_document(document: SpawnDocument) -> tuple[SpawnObject, ...]:
    return tuple(
        SpawnObject(
            section_name=section.name,
            source_line=section.line,
            properties=tuple(SpawnProperty(entry.key, entry.value, entry.line) for entry in section.entries),
        )
        for section in document.sections
    )
