"""Read-only Git inspection for repositories inside configured user roots."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

from jarvis.tools.windows import WindowsTools

MAX_GIT_OUTPUT_CHARS = 32_000


class GitToolError(ValueError):
    """Git is unavailable, the path is not an allowed repository, or inspection failed."""


class GitTools:
    def __init__(self, windows: WindowsTools) -> None:
        self.windows = windows

    def _repository(self, path: str) -> Path:
        executable = shutil.which("git")
        if not executable:
            raise GitToolError("Git was not found on this computer")
        try:
            target = self.windows.resolve_allowed_path(path)
        except (OSError, ValueError) as exc:
            raise GitToolError(str(exc)) from exc
        if not target.is_dir():
            raise GitToolError("Repository path must be an existing directory")
        result = self._run_raw(executable, target, ["rev-parse", "--show-toplevel"])
        try:
            root = Path(result.strip()).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise GitToolError("Git returned an invalid repository path") from exc
        if not any(root == allowed or allowed in root.parents for allowed in self.windows.allowed_roots):
            raise GitToolError("Git repository is outside configured allowed roots")
        return root

    @staticmethod
    def _run_raw(executable: str, cwd: Path, arguments: list[str]) -> str:
        environment = os.environ.copy()
        environment["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            result = subprocess.run(
                [
                    executable,
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "diff.external=",
                    "-C",
                    str(cwd),
                    *arguments,
                ],
                cwd=cwd,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                shell=False,
                env=environment,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitToolError(f"Git inspection failed: {exc}") from exc
        if result.returncode:
            message = result.stderr.strip() or "Git returned a non-zero status"
            raise GitToolError(message[:500])
        return result.stdout[:MAX_GIT_OUTPUT_CHARS]

    def status(self, path: str) -> dict[str, Any]:
        root = self._repository(path)
        branch = self._run_raw(shutil.which("git") or "git", root, ["branch", "--show-current"]).strip()
        summary = self._run_raw(
            shutil.which("git") or "git", root, ["status", "--short", "--branch", "--untracked-files=normal"]
        ).strip()
        return {"repository": str(root), "branch": branch, "status": summary}

    @staticmethod
    def _file_hash(
        executable: str, root: Path, relative_path: str, *, staged: bool
    ) -> str | None:
        relative = PurePosixPath(relative_path)
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            return None
        if staged:
            environment = os.environ.copy()
            environment["GIT_OPTIONAL_LOCKS"] = "0"
            try:
                size = subprocess.run(
                    [executable, "-C", str(root), "cat-file", "-s", f":{relative_path}"],
                    cwd=root, check=False, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=15, shell=False, env=environment,
                )
                if size.returncode or not size.stdout.strip().isdigit():
                    return None
                if int(size.stdout.strip()) > 50 * 1024 * 1024:
                    return None
                blob = subprocess.run(
                    [executable, "-C", str(root), "cat-file", "blob", f":{relative_path}"],
                    cwd=root, check=False, capture_output=True, timeout=15, shell=False,
                    env=environment,
                )
            except (OSError, subprocess.TimeoutExpired):
                return None
            if blob.returncode or len(blob.stdout) > 50 * 1024 * 1024:
                return None
            return hashlib.sha256(blob.stdout).hexdigest()

        candidate = root.joinpath(*relative.parts)
        try:
            if candidate.is_symlink():
                return None
            resolved = candidate.resolve(strict=True)
            if resolved != root and root not in resolved.parents:
                return None
            if not resolved.is_file() or resolved.stat().st_size > 50 * 1024 * 1024:
                return None
            digest = hashlib.sha256()
            with resolved.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except (OSError, RuntimeError):
            return None

    def diff(self, path: str, staged: bool = False) -> dict[str, Any]:
        root = self._repository(path)
        executable = shutil.which("git") or "git"
        arguments = ["diff", "--no-ext-diff", "--no-textconv", "--unified=3"]
        names_arguments = ["diff", "--name-only", "-z"]
        if staged:
            arguments.append("--cached")
            names_arguments.append("--cached")
        content = self._run_raw(executable, root, arguments)
        names = self._run_raw(executable, root, names_arguments)
        file_hashes = {}
        paths = [item for item in names.split("\0") if item]
        for relative_path in paths[:100]:
            digest = self._file_hash(executable, root, relative_path, staged=staged)
            if digest:
                file_hashes[relative_path.replace("\\", "/")] = digest
        try:
            head_sha = self._run_raw(executable, root, ["rev-parse", "--verify", "HEAD"]).strip()
        except GitToolError:
            head_sha = None
        return {
            "repository": str(root),
            "diff": content,
            "truncated": len(content) >= MAX_GIT_OUTPUT_CHARS,
            "head_sha": head_sha,
            "file_hashes": file_hashes,
            "file_hashes_truncated": len(names) >= MAX_GIT_OUTPUT_CHARS or len(paths) > 100,
        }

    def recent_commits(self, path: str, limit: int = 10) -> dict[str, Any]:
        if not 1 <= limit <= 50:
            raise GitToolError("limit must be between 1 and 50")
        root = self._repository(path)
        executable = shutil.which("git") or "git"
        environment = os.environ.copy()
        environment["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            head = subprocess.run(
                [executable, "-c", "core.fsmonitor=false", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                cwd=root,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                shell=False,
                env=environment,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitToolError(f"Git history inspection failed: {exc}") from exc
        if head.returncode:
            return {"repository": str(root), "commits": []}
        content = self._run_raw(
            executable,
            root,
            ["log", f"-{limit}", "--format=%h%x09%ad%x09%s", "--date=iso-strict"],
        )
        return {"repository": str(root), "commits": content.splitlines()}
