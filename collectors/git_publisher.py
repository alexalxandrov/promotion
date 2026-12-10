"""Publish only diagnostics/latest.json after strict Git safety checks."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


EXPECTED_REMOTES = {
    "https://github.com/alexalxandrov/promotion",
    "git@github.com:alexalxandrov/promotion",
    "ssh://git@github.com/alexalxandrov/promotion",
}


class GitPublisher:
    def __init__(self, root_dir: Path, timeout: int = 25):
        self.root_dir = root_dir.resolve()
        self.timeout = timeout

    def _git(self, *args: str, timeout: int | None = None):
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        return subprocess.run(
            ["git", *args],
            cwd=self.root_dir,
            capture_output=True,
            text=True,
            timeout=timeout or self.timeout,
            env=env,
            check=False,
        )

    @staticmethod
    def _normalise_remote(value: str) -> str:
        return value.strip().lower().removesuffix(".git").rstrip("/")

    def publish(self, report_path: Path) -> str:
        relative = report_path.resolve().relative_to(self.root_dir).as_posix()
        if relative != "diagnostics/latest.json":
            return "skipped_unexpected_path"

        try:
            root = self._git("rev-parse", "--show-toplevel")
            if root.returncode or Path(root.stdout.strip()).resolve() != self.root_dir:
                return "skipped_not_repository_root"

            remote = self._git("remote", "get-url", "origin")
            if remote.returncode:
                return "skipped_no_origin"
            if self._normalise_remote(remote.stdout) not in EXPECTED_REMOTES:
                return "skipped_untrusted_origin"

            branch = self._git("branch", "--show-current")
            if branch.returncode or branch.stdout.strip() != "main":
                return "skipped_not_on_main"

            status = self._git("status", "--porcelain", "--untracked-files=all")
            if status.returncode:
                return "skipped_git_status_error"
            changed_paths = []
            for line in status.stdout.splitlines():
                path = line[3:].strip()
                if " -> " in path:
                    path = path.split(" -> ", 1)[1]
                changed_paths.append(path)
            if any(path != relative for path in changed_paths):
                return "skipped_worktree_not_clean"

            ignore_guard = self._git(
                "check-ignore", "--no-index", "--quiet",
                "diagnostics/runs/.privacy-check"
            )
            if ignore_guard.returncode != 0:
                return "skipped_diagnostics_not_ignored"

            tracked_runs = self._git("ls-files", "--", "diagnostics/runs/")
            if tracked_runs.returncode != 0 or tracked_runs.stdout.strip():
                return "skipped_tracked_diagnostic_artifacts"

            staged = self._git("diff", "--cached", "--name-only")
            if staged.returncode or staged.stdout.strip():
                return "skipped_existing_staged_changes"

            fetch = self._git("fetch", "--quiet", "origin", "main", timeout=35)
            if fetch.returncode:
                return "push_unavailable_fetch_failed"

            head = self._git("rev-parse", "HEAD")
            upstream = self._git("rev-parse", "refs/remotes/origin/main")
            if (
                head.returncode or upstream.returncode
                or head.stdout.strip() != upstream.stdout.strip()
            ):
                return "skipped_local_branch_not_synced"

            add = self._git("add", "--", relative)
            if add.returncode:
                return "push_failed_git_add"

            staged_after_add = self._git("diff", "--cached", "--name-only")
            if staged_after_add.returncode:
                self._git("reset", "--", relative)
                return "push_failed_stage_check"
            if staged_after_add.stdout.strip().splitlines() != [relative]:
                self._git("reset", "--", relative)
                return "skipped_unexpected_staged_files"

            changed = self._git("diff", "--cached", "--quiet", "--", relative)
            if changed.returncode == 0:
                self._git("reset", "--", relative)
                return "no_report_changes"
            if changed.returncode != 1:
                self._git("reset", "--", relative)
                return "push_failed_diff_check"

            commit = self._git(
                "commit", "--only", "-m",
                "Publish sanitized runtime diagnostics",
                "--", relative,
            )
            if commit.returncode:
                self._git("reset", "--", relative)
                return "push_failed_commit"

            push = self._git(
                "push", "origin", "HEAD:refs/heads/main", timeout=35
            )
            if push.returncode:
                # HEAD matched origin/main before this one-file diagnostics commit.
                # Undo only our new commit, keeping the generated report in the worktree.
                self._git("reset", "--mixed", "HEAD^")
                return "push_failed_auth_or_network"

            return "published_to_github"
        except subprocess.TimeoutExpired:
            return "push_timeout"
        except Exception:
            return "push_failed_unexpected_error"
