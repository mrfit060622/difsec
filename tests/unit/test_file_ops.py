"""infrastructure/deploy/file_ops.py — replace_directory's empty-source guard.

Real incident (2026-09-22): a deploy step with an empty publish_dir still passed
`source_dir.is_dir()`, so robocopy /MIR against it deleted every file already in the live
destination. These tests exercise the real filesystem + real robocopy (Windows-native, no
monkeypatching) since the whole point of the guard is what actually happens on disk.
"""

from __future__ import annotations

from psycortex.infrastructure.deploy import file_ops


def test_replace_directory_refuses_an_empty_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "already-live.txt").write_text("do not delete me")

    result = file_ops.replace_directory(source, destination)

    assert result.success is False
    assert "vazio" in result.error.lower()
    assert (destination / "already-live.txt").exists()


def test_replace_directory_refuses_a_source_with_only_empty_subdirectories(tmp_path):
    source = tmp_path / "source"
    (source / "empty-subdir").mkdir(parents=True)
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "already-live.txt").write_text("do not delete me")

    result = file_ops.replace_directory(source, destination)

    assert result.success is False
    assert (destination / "already-live.txt").exists()


def test_replace_directory_mirrors_a_non_empty_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "app.dll").write_text("new build")
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "stale.txt").write_text("old build leftover")

    result = file_ops.replace_directory(source, destination)

    assert result.success is True
    assert (destination / "app.dll").read_text() == "new build"
    # /MIR removes anything not present in source — that's the intended drift-elimination.
    assert not (destination / "stale.txt").exists()


def test_replace_directory_accepts_a_source_with_a_file_in_a_nested_subdirectory(tmp_path):
    source = tmp_path / "source"
    (source / "bin").mkdir(parents=True)
    (source / "bin" / "app.dll").write_text("new build")
    destination = tmp_path / "destination"

    result = file_ops.replace_directory(source, destination)

    assert result.success is True
    assert (destination / "bin" / "app.dll").read_text() == "new build"
