"""Extension points for game-specific formats and external binary tools."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from .ltx import SpawnDocument
from .validation import ObjectSchema
from .workspace import CompiledSpawn, SpawnWorkspace


@dataclass(frozen=True)
class FormatCapabilities:
    can_import_text: bool = False
    can_import_binary: bool = False
    can_export_binary: bool = False


@runtime_checkable
class GameAdapter(Protocol):
    adapter_id: str
    display_name: str
    capabilities: FormatCapabilities
    object_schema: ObjectSchema


@runtime_checkable
class SpawnBackend(Protocol):
    """Contract for external packed-spawn/workspace conversion tools."""

    backend_id: str
    display_name: str

    def unpack_binary(self, path: Path, output_dir: Path, **options: object) -> SpawnWorkspace: ...
    def compile_workspace(self, source_dir: Path, output_file: Path, **options: object) -> CompiledSpawn: ...
