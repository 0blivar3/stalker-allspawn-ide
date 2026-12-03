"""Results returned by external spawn conversion backends."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessReport:
    command: tuple[str, ...]
    stdout: str
    stderr: str


@dataclass(frozen=True)
class SpawnWorkspace:
    root: Path
    entry_file: Path
    report: ProcessReport


@dataclass(frozen=True)
class CompiledSpawn:
    path: Path
    report: ProcessReport
