"""CLI rejects invalid index paths and unindexed projects instead of reporting success."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from codeprism.cli import app
from codeprism.core.paths import get_db_path

runner = CliRunner()


@pytest.fixture
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every CLI index database under tmp_path."""
    data = tmp_path / "data"
    monkeypatch.setattr("codeprism.core.paths.get_data_dir", lambda: data)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    return data


def test_index_rejects_nonexistent_path(tmp_path: Path, isolated_data: Path) -> None:
    """A typo in the project path must not create an empty index and report Done."""
    missing = tmp_path / "missing"
    result = runner.invoke(app, ["index", str(missing)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert "does not exist" in result.stderr
    assert str(missing) in result.stderr
    assert not get_db_path(missing).exists()


def test_index_rejects_file_path(tmp_path: Path, isolated_data: Path) -> None:
    """A file is not a project directory and must be rejected before opening storage."""
    source = tmp_path / "app.py"
    source.write_text("def main(): pass\n", encoding="utf-8")

    result = runner.invoke(app, ["index", str(source)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert "not a directory" in result.stderr
    assert str(source) in result.stderr
    assert not get_db_path(source).exists()


def test_index_empty_directory_succeeds_and_reports_no_supported_files(
    tmp_path: Path, isolated_data: Path
) -> None:
    """A valid directory with nothing to index still succeeds, but says why it is empty."""
    project = tmp_path / "empty"
    project.mkdir()
    (project / "notes.txt").write_text("not source code\n", encoding="utf-8")

    result = runner.invoke(app, ["index", str(project), "--languages", "python", "--workers", "1"])

    assert result.exit_code == 0, result.output
    assert "No supported files" in result.stdout
    assert "Done. 0 files" in result.stdout
    assert get_db_path(project).exists()


@pytest.mark.parametrize(
    "args",
    [
        ["stats"],
        ["stats", "--json"],
        ["search", "app"],
        ["context", "app.py::main"],
        ["impact", "app.py::main"],
        ["callers", "app.py::main"],
        ["summary", "app.py"],
        ["scan", ".", "--all"],
    ],
)
def test_unindexed_project_commands_fail_with_index_hint(
    tmp_path: Path, isolated_data: Path, args: list[str]
) -> None:
    """Query commands and scan --all must not turn an unindexed project into a clean result."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "app.py").write_text("def main(): pass\n", encoding="utf-8")

    result = runner.invoke(app, [*args, "--project", str(project)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == f"this project is not indexed, run `codeprism index {project}`\n"


def test_unindexed_query_does_not_create_database(tmp_path: Path, isolated_data: Path) -> None:
    """A read-only query on an unindexed project must not leave an empty DB behind."""
    project = tmp_path / "project"
    project.mkdir()

    result = runner.invoke(app, ["stats", "--project", str(project)])

    assert result.exit_code == 1, result.output
    assert result.stderr == f"this project is not indexed, run `codeprism index {project}`\n"
    assert not get_db_path(project).exists()


def test_scan_all_positional_project_path_is_checked(tmp_path: Path, isolated_data: Path) -> None:
    """`scan --all <project>` checks that project instead of silently scanning the cwd."""
    project = tmp_path / "project"
    project.mkdir()

    result = runner.invoke(app, ["scan", "--all", str(project)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == f"this project is not indexed, run `codeprism index {project}`\n"


def test_scan_all_positional_project_path_scans_indexed_project(
    tmp_path: Path, isolated_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`scan --all <project>` scans the indexed project even from another cwd."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "app.py").write_text("def main(): pass\n", encoding="utf-8")
    indexed = runner.invoke(app, ["index", str(project), "--languages", "python", "--workers", "1"])
    assert indexed.exit_code == 0, indexed.output
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)

    result = runner.invoke(app, ["scan", "--all", str(project)])

    assert result.exit_code == 0, result.output
    assert "1 files · 0 issue(s) found" in result.stdout


def test_scan_all_rejects_file_target_when_project_is_default(
    tmp_path: Path, isolated_data: Path
) -> None:
    """`scan --all <file>` is invalid input rather than a silent cwd scan."""
    source = tmp_path / "app.py"
    source.write_text("def main(): pass\n", encoding="utf-8")

    result = runner.invoke(app, ["scan", "--all", str(source)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert "expects a project directory, not a file" in result.stderr


def test_scan_all_nonexistent_positional_project_path_is_checked(
    tmp_path: Path, isolated_data: Path
) -> None:
    """A missing positional project path must not fall back to scanning the cwd."""
    missing = tmp_path / "missing"

    result = runner.invoke(app, ["scan", "--all", str(missing)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == f"this project is not indexed, run `codeprism index {missing}`\n"


def test_query_after_indexing_empty_directory_reports_not_indexed(
    tmp_path: Path, isolated_data: Path
) -> None:
    """An index with zero files is still not a usable index for query commands."""
    project = tmp_path / "empty"
    project.mkdir()
    indexed = runner.invoke(app, ["index", str(project), "--languages", "python", "--workers", "1"])
    assert indexed.exit_code == 0, indexed.output

    result = runner.invoke(app, ["stats", "--project", str(project)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == f"this project is not indexed, run `codeprism index {project}`\n"


def test_scan_all_refuses_clean_result_when_no_indexed_files_can_be_read(
    tmp_path: Path, isolated_data: Path
) -> None:
    """A stale index whose files are all gone must not report a clean scan."""
    project = tmp_path / "project"
    project.mkdir()
    source = project / "app.py"
    source.write_text("def main(): pass\n", encoding="utf-8")
    indexed = runner.invoke(app, ["index", str(project), "--languages", "python", "--workers", "1"])
    assert indexed.exit_code == 0, indexed.output
    source.unlink()

    result = runner.invoke(app, ["scan", ".", "--all", "--project", str(project)])

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert "Scan complete" not in result.stdout
    assert "No indexed files could be read" in result.stderr


def test_scan_all_reports_scanned_file_count_when_some_files_are_missing(
    tmp_path: Path, isolated_data: Path
) -> None:
    """A readable subset still scans, and the summary counts files actually read."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "a.py").write_text("def a(): pass\n", encoding="utf-8")
    (project / "b.py").write_text("def b(): pass\n", encoding="utf-8")
    indexed = runner.invoke(app, ["index", str(project), "--languages", "python", "--workers", "1"])
    assert indexed.exit_code == 0, indexed.output
    (project / "b.py").unlink()

    result = runner.invoke(app, ["scan", ".", "--all", "--project", str(project)])

    assert result.exit_code == 0, result.output
    assert "1 files · 0 issue(s) found" in result.stdout
    assert "Warning: skipped 1 indexed file(s) that could not be read." in result.stderr
