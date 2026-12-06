"""Módulo 07 — Context Engine: a lightweight, language-agnostic filesystem scanner that produces
a ProjectContext for a target repository.

Deliberately NOT a semantic/AST indexer and NOT persisted between runs — see
docs/decisions/0002-context-engine-filesystem-scanner.md for the scope rationale. Every code path
here degrades gracefully; this class must never raise, since project context is enrichment for
specialists, not a hard pipeline requirement.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from psycortex.domain.ports import ProjectContext
from psycortex.infrastructure.context.scan_limits import MAX_FILES_SCANNED, is_excluded_dir, safe_read_text

_MAX_SUMMARY_CHARS = 6000
_README_EXCERPT_CHARS = 2000
_MAX_DEPENDENCIES = 20

_MARKER_FILES = {
    "package.json": "JavaScript/TypeScript (npm)",
    "requirements.txt": "Python (pip)",
    "pyproject.toml": "Python (pyproject)",
    "go.mod": "Go",
    "pom.xml": "Java (Maven)",
    "build.gradle": "Java/Kotlin (Gradle)",
    "Gemfile": "Ruby (Bundler)",
    "composer.json": "PHP (Composer)",
}
_CSPROJ_LANGUAGE = "C# (.NET)"

_EXTENSION_LANGUAGE = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".jsx": "JavaScript", ".java": "Java", ".go": "Go", ".rb": "Ruby", ".php": "PHP",
    ".cs": "C#", ".cpp": "C++", ".c": "C", ".rs": "Rust", ".kt": "Kotlin", ".swift": "Swift",
}

_DEPENDENCY_TOKEN_PATTERN = re.compile(r"[<>=!~\[; ]")


def _extract_readme_excerpt(repository_path: Path) -> str | None:
    for name in ("README.md", "README.rst", "README.txt", "readme.md"):
        candidate = repository_path / name
        if candidate.is_file():
            text = safe_read_text(candidate)
            if text:
                return text[:_README_EXCERPT_CHARS]
    return None


def _dependency_name(raw: str) -> str:
    return _DEPENDENCY_TOKEN_PATTERN.split(raw, maxsplit=1)[0].strip()


def _deps_from_package_json(path: Path) -> list[str]:
    text = safe_read_text(path)
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    return list(data.get("dependencies", {}).keys())[:_MAX_DEPENDENCIES]


def _deps_from_requirements_txt(path: Path) -> list[str]:
    text = safe_read_text(path)
    if not text:
        return []
    names = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = _dependency_name(line)
        if name:
            names.append(name)
    return names[:_MAX_DEPENDENCIES]


def _deps_from_pyproject_toml(path: Path) -> list[str]:
    text = safe_read_text(path)
    if not text:
        return []
    # Best-effort: pull package names out of a PEP 621 `dependencies = [...]` array without a
    # full TOML parser — good enough for a context summary, not a build tool. Poetry-style
    # `[tool.poetry.dependencies]` tables use a different shape and aren't handled here.
    match = re.search(r"dependencies\s*=\s*\[(.*?)\]", text, re.DOTALL)
    if not match:
        return []
    names = [_dependency_name(entry) for entry in re.findall(r'"([^"]+)"', match.group(1))]
    return [n for n in names if n][:_MAX_DEPENDENCIES]


_DEPENDENCY_EXTRACTORS = {
    "package.json": _deps_from_package_json,
    "requirements.txt": _deps_from_requirements_txt,
    "pyproject.toml": _deps_from_pyproject_toml,
}


def _recent_commits(repository_path: Path, limit: int = 10) -> list[str]:
    if not (repository_path / ".git").exists():
        return []
    git_binary = shutil.which("git")
    if git_binary is None:
        return []
    try:
        result = subprocess.run(
            [git_binary, "log", f"-n{limit}", "--oneline"],
            cwd=repository_path,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


class FilesystemContextEngine:
    def build_context(self, repository_path: Path) -> ProjectContext:
        repository_path = Path(repository_path)
        if not repository_path.is_dir():
            return ProjectContext(summary=f"No repository context available: '{repository_path}' is not an accessible directory.")

        top_level_dirs = sorted(
            entry.name for entry in repository_path.iterdir() if entry.is_dir() and not is_excluded_dir(entry.name)
        )

        markers_found: list[str] = []
        key_dependencies: list[str] = []
        extension_counts: Counter[str] = Counter()
        file_count = 0

        for root, dirnames, filenames in os.walk(repository_path):
            dirnames[:] = sorted(d for d in dirnames if not is_excluded_dir(d))
            if file_count >= MAX_FILES_SCANNED:
                break
            for filename in sorted(filenames):
                if file_count >= MAX_FILES_SCANNED:
                    break
                file_count += 1
                path = Path(root) / filename

                if filename in _MARKER_FILES and filename not in markers_found:
                    markers_found.append(filename)
                    key_dependencies.extend(_DEPENDENCY_EXTRACTORS.get(filename, lambda _p: [])(path))
                elif filename.endswith(".csproj") and ".csproj" not in markers_found:
                    markers_found.append(".csproj")

                if path.suffix in _EXTENSION_LANGUAGE:
                    extension_counts[path.suffix] += 1

        detected_languages = [_MARKER_FILES[m] for m in markers_found if m in _MARKER_FILES]
        if ".csproj" in markers_found:
            detected_languages.append(_CSPROJ_LANGUAGE)
        for ext, _count in extension_counts.most_common(5):
            language = _EXTENSION_LANGUAGE[ext]
            if language not in detected_languages:
                detected_languages.append(language)

        readme_excerpt = _extract_readme_excerpt(repository_path)
        recent_commits = _recent_commits(repository_path)
        key_dependencies = key_dependencies[:_MAX_DEPENDENCIES]

        summary_parts = [f"Repository: {repository_path}"]
        if top_level_dirs:
            summary_parts.append(f"Top-level directories: {', '.join(top_level_dirs[:20])}")
        if detected_languages:
            summary_parts.append(f"Detected languages/frameworks: {', '.join(detected_languages)}")
        if key_dependencies:
            summary_parts.append(f"Key dependencies: {', '.join(key_dependencies)}")
        if readme_excerpt:
            summary_parts.append(f"README excerpt:\n{readme_excerpt}")
        if recent_commits:
            summary_parts.append("Recent commits:\n" + "\n".join(f"- {c}" for c in recent_commits))

        summary = "\n\n".join(summary_parts)
        truncated = len(summary) > _MAX_SUMMARY_CHARS
        if truncated:
            summary = summary[:_MAX_SUMMARY_CHARS] + "\n\n[...truncated...]"

        return ProjectContext(
            summary=summary,
            detected_languages=detected_languages,
            key_dependencies=key_dependencies,
            recent_commits=recent_commits,
            readme_excerpt=readme_excerpt,
            file_count_scanned=file_count,
            truncated=truncated,
        )
