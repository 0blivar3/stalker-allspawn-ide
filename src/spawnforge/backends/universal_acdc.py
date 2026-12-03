"""Safe process integration for the external Universal ACDC tool."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Sequence

from spawnforge.core.workspace import CompiledSpawn, ProcessReport, SpawnWorkspace


class BackendError(RuntimeError):
    """An external spawn conversion failed or produced no expected output."""


class UniversalACDCBackend:
    """Call Universal ACDC through its documented command line interface.

    The tool remains a separately installed dependency. Operations use isolated
    working directories and stage outputs so failures do not overwrite user data.
    """

    backend_id = "universal-acdc"
    display_name = "Universal ACDC"

    def __init__(self, executable: Path, timeout_seconds: int = 1800) -> None:
        self.executable = executable.expanduser().resolve()
        self.timeout_seconds = timeout_seconds
        if not self.executable.is_file():
            raise BackendError(f"Universal ACDC executable not found: {self.executable}")

    def _launcher(self) -> tuple[list[str], dict[str, str]]:
        if self.executable.suffix.lower() == ".py":
            return [sys.executable, str(self.executable)], os.environ.copy()
        if self.executable.suffix.lower() == ".pl":
            perl = shutil.which("perl")
            if perl is None:
                raise BackendError("This Universal ACDC install is a Perl script, but Perl was not found on PATH.")
            env = os.environ.copy()
            perl5lib = str(self.executable.parent)
            if env.get("PERL5LIB"):
                perl5lib += os.pathsep + env["PERL5LIB"]
            env["PERL5LIB"] = perl5lib
            return [perl, str(self.executable)], env
        return [str(self.executable)], os.environ.copy()

    def _run(self, arguments: Sequence[str], work_dir: Path) -> ProcessReport:
        launcher, env = self._launcher()
        command = tuple([*launcher, *map(str, arguments)])
        # Copy local INI configuration where ACDC looks for it without allowing
        # its generated logs/guids/scan files to modify the tool installation.
        for config in self.executable.parent.glob("*.ini"):
            try:
                shutil.copy2(config, work_dir / config.name)
            except OSError as error:
                raise BackendError(f"Could not prepare ACDC config {config.name}: {error}") from error

        try:
            completed = subprocess.run(
                command,
                cwd=work_dir,
                env=env,
                capture_output=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as error:
            raise BackendError(f"Could not start Universal ACDC: {error}") from error
        except PermissionError as error:
            raise BackendError(f"Universal ACDC cannot be run: {error}") from error
        except subprocess.TimeoutExpired as error:
            raise BackendError(f"Universal ACDC exceeded the {self.timeout_seconds}s timeout.") from error

        stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace")
        report = ProcessReport(command, stdout, stderr)
        if completed.returncode != 0:
            detail = stderr.strip() or stdout.strip() or f"exit code {completed.returncode}"
            raise BackendError(f"Universal ACDC failed ({completed.returncode}):\n{detail}")
        return report

    def unpack_binary(
        self,
        path: Path,
        output_dir: Path,
        *,
        graph_dir: Path | None = None,
        scan_dir: Path | None = None,
        level_spawn: bool = False,
    ) -> SpawnWorkspace:
        source = path.expanduser().resolve()
        target = output_dir.expanduser().resolve()
        if not source.is_file():
            raise BackendError(f"Spawn file not found: {source}")
        if target.exists():
            raise BackendError(f"Output folder already exists: {target}. Choose a new, empty path.")
        if graph_dir is not None and not (graph_dir / "game.graph").is_file():
            raise BackendError(f"No game.graph file found in: {graph_dir}")
        if scan_dir is not None and not scan_dir.is_dir():
            raise BackendError(f"Config scan folder not found: {scan_dir}")

        target.parent.mkdir(parents=True, exist_ok=True)
        staging_parent = Path(tempfile.mkdtemp(prefix=".spawnforge-import-", dir=target.parent))
        staged_output = staging_parent / "workspace"
        args = ["-d", str(source), "-out", str(staged_output)]
        if graph_dir is not None:
            args.extend(["-g", str(graph_dir.expanduser().resolve())])
        if scan_dir is not None:
            args.extend(["-scan", str(scan_dir.expanduser().resolve())])
        if level_spawn:
            args.append("-level")
        else:
            args.extend(["-sort", "complex"])

        try:
            with tempfile.TemporaryDirectory(prefix="spawnforge-acdc-runtime-") as runtime:
                report = self._run(args, Path(runtime))
            entry_name = "level_spawn.ltx" if level_spawn else "all.ltx"
            staged_entry = staged_output / entry_name
            if not staged_entry.is_file() or staged_entry.stat().st_size == 0:
                raise BackendError(f"ACDC exited successfully but did not create {entry_name}.")
            os.replace(staged_output, target)
            return SpawnWorkspace(target, target / entry_name, report)
        except Exception:
            shutil.rmtree(staging_parent, ignore_errors=True)
            raise
        finally:
            if staging_parent.exists():
                shutil.rmtree(staging_parent, ignore_errors=True)

    def compile_workspace(
        self,
        source_dir: Path,
        output_file: Path,
        *,
        scan_dir: Path | None = None,
        level_spawn: bool = False,
    ) -> CompiledSpawn:
        source = source_dir.expanduser().resolve()
        target = output_file.expanduser().resolve()
        if not source.is_dir():
            raise BackendError(f"Unpacked workspace folder not found: {source}")
        required_entry = "level_spawn.ltx" if level_spawn else "all.ltx"
        if not (source / required_entry).is_file():
            raise BackendError(f"Workspace is missing {required_entry}: {source}")
        if target == source or source in target.parents:
            raise BackendError("Choose an output file outside the unpacked workspace folder.")
        if scan_dir is not None and not scan_dir.is_dir():
            raise BackendError(f"Config scan folder not found: {scan_dir}")

        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=".spawnforge-", suffix=target.suffix or ".spawn", dir=target.parent)
        os.close(handle)
        staged_output = Path(temp_name)
        staged_output.unlink()
        args = ["-compile", str(source), "-out", str(staged_output)]
        if scan_dir is not None:
            args.extend(["-scan", str(scan_dir.expanduser().resolve())])
        if level_spawn:
            args.append("-level")

        try:
            with tempfile.TemporaryDirectory(prefix="spawnforge-acdc-runtime-") as runtime:
                report = self._run(args, Path(runtime))
            if not staged_output.is_file() or staged_output.stat().st_size == 0:
                raise BackendError("ACDC exited successfully but did not create a non-empty spawn file.")
            os.replace(staged_output, target)
            return CompiledSpawn(target, report)
        except Exception:
            staged_output.unlink(missing_ok=True)
            raise
