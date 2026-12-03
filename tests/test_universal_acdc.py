import pytest

from spawnforge.backends.universal_acdc import BackendError, UniversalACDCBackend


@pytest.fixture
def fake_acdc(tmp_path):
    executable = tmp_path / "fake acdc.py"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "def value(flag): return pathlib.Path(args[args.index(flag) + 1])\n"
        "if args[0] == '-d':\n"
        "    out = value('-out'); out.mkdir(parents=True, exist_ok=True)\n"
        "    name = 'level_spawn.ltx' if '-level' in args else 'all.ltx'\n"
        "    (out / name).write_text('[header]\\nversion = 1\\n', encoding='utf-8')\n"
        "elif args[0] == '-compile':\n"
        "    out = value('-out')\n"
        "    if value('-compile').name == 'fail-workspace':\n"
        "        print('deliberate test failure', file=sys.stderr); sys.exit(7)\n"
        "    out.write_bytes(b'compiled spawn')\n"
        "else:\n"
        "    sys.exit(9)\n",
        encoding="utf-8",
    )
    return executable


def test_unpack_builds_workspace_with_safe_argv_and_optional_paths(tmp_path, fake_acdc):
    source = tmp_path / "source spawn.spawn"
    source.write_bytes(b"packed input")
    graph = tmp_path / "graph files"
    graph.mkdir()
    (graph / "game.graph").write_bytes(b"graph")
    configs = tmp_path / "mod configs"
    configs.mkdir()
    target = tmp_path / "new workspace"

    result = UniversalACDCBackend(fake_acdc).unpack_binary(
        source,
        target,
        graph_dir=graph,
        scan_dir=configs,
    )

    assert result.root == target
    assert result.entry_file.read_text(encoding="utf-8").startswith("[header]")
    assert "-d" in result.report.command
    assert str(source) in result.report.command
    assert str(graph) in result.report.command
    assert str(configs) in result.report.command
    assert not list(tmp_path.glob(".spawnforge-import-*"))


def test_unpack_level_spawn_and_refuse_existing_workspace(tmp_path, fake_acdc):
    source = tmp_path / "level.spawn"
    source.write_bytes(b"packed")
    target = tmp_path / "workspace"

    result = UniversalACDCBackend(fake_acdc).unpack_binary(source, target, level_spawn=True)
    assert result.entry_file.name == "level_spawn.ltx"
    with pytest.raises(BackendError, match="already exists"):
        UniversalACDCBackend(fake_acdc).unpack_binary(source, target)


def test_compile_stages_output_and_preserves_old_file_on_failure(tmp_path, fake_acdc):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "all.ltx").write_text("[header]\n", encoding="utf-8")
    output = tmp_path / "all.spawn"

    result = UniversalACDCBackend(fake_acdc).compile_workspace(workspace, output)
    assert output.read_bytes() == b"compiled spawn"
    assert result.path == output
    assert str(workspace) in result.report.command

    failed_workspace = tmp_path / "fail-workspace"
    failed_workspace.mkdir()
    (failed_workspace / "all.ltx").write_text("[header]\n", encoding="utf-8")
    output.write_bytes(b"keep old output")
    with pytest.raises(BackendError, match="deliberate test failure"):
        UniversalACDCBackend(fake_acdc).compile_workspace(failed_workspace, output)
    assert output.read_bytes() == b"keep old output"
    assert not list(tmp_path.glob(".spawnforge-*.spawn"))


def test_compile_rejects_output_inside_workspace(tmp_path, fake_acdc):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "all.ltx").write_text("[header]\n", encoding="utf-8")
    with pytest.raises(BackendError, match="outside the unpacked workspace"):
        UniversalACDCBackend(fake_acdc).compile_workspace(workspace, workspace / "all.spawn")
