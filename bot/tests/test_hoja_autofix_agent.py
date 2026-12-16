from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil

import pytest

from scripts import hoja_autofix_agent as agent


@dataclass
class FakeResult:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


class FakeRunner:
    def __init__(self, responses: dict[tuple[str, ...], FakeResult] | None = None):
        self.responses = responses or {}
        self.calls: list[tuple[str, ...]] = []
        self.inputs: list[str | None] = []

    def run(self, cmd, cwd=None, input_text=None, timeout=None):
        key = tuple(str(part) for part in cmd)
        self.calls.append(key)
        self.inputs.append(input_text)
        return self.responses.get(key, FakeResult())


def make_config(tmp_path: Path, **overrides):
    repo = tmp_path / "hoja-ai-restaurant-recorder"
    repo.mkdir()
    config = agent.AutofixConfig(
        repo_root=repo,
        state_dir=repo / ".autofix_state",
        run_dir=repo / ".autofix_runs",
        allowed_repo_root=repo,
        service_name="hoja_recorder.service",
        cooldown_seconds=3600,
        dry_run=False,
        codex_bin="codex",
        verification_commands=(("python3", "-m", "py_compile", "src/linet.py"),),
    )
    return agent.replace_config(config, **overrides)


def test_validate_repo_scope_rejects_paths_outside_allowed_root(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(ValueError):
        agent.validate_repo_scope(outside, allowed)


def test_extract_failure_signature_from_journal_traceback():
    log_text = """
Jul 23 10:00:00 host gunicorn[1]: INFO ok
Jul 23 10:00:01 host gunicorn[1]: Traceback (most recent call last):
Jul 23 10:00:01 host gunicorn[1]:   File "/code/hoja_dog_integrated/bot/src/linet.py", line 5028, in callback
Jul 23 10:00:01 host gunicorn[1]: RuntimeError: reply_message failed
"""

    signature = agent.extract_failure_signature(log_text)

    assert signature is not None
    assert signature.kind == "traceback"
    assert signature.summary == "RuntimeError: reply_message failed"
    assert len(signature.digest) == 16


def test_run_once_skips_when_no_failure_in_journal(tmp_path):
    config = make_config(tmp_path)
    runner = FakeRunner(
        {
            ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240"): FakeResult(stdout="all good"),
        }
    )

    result = agent.run_once(config, runner=runner)

    assert result.status == "no_failure"
    assert not any(call[:2] == ("codex", "exec") for call in runner.calls)


def test_run_once_aborts_on_dirty_worktree_before_codex(tmp_path):
    config = make_config(tmp_path)
    runner = FakeRunner(
        {
            ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240"): FakeResult(
                stdout="Traceback\nValueError: broken parser"
            ),
            ("git", "status", "--porcelain"): FakeResult(stdout=" M src/linet.py\n"),
        }
    )

    result = agent.run_once(config, runner=runner)

    assert result.status == "dirty_worktree"
    assert not any(call[:2] == ("codex", "exec") for call in runner.calls)


def test_run_once_recovers_local_postgres_before_invoking_codex(tmp_path):
    config = make_config(tmp_path)
    journal_call = ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240")
    runner = FakeRunner(
        {
            journal_call: FakeResult(
                stdout=(
                    "Traceback\n"
                    'psycopg2.OperationalError: connection to server at "127.0.0.1", port 5432 failed: Connection refused\n'
                )
            ),
            ("sudo", "systemctl", "restart", "postgresql@14-main.service"): FakeResult(),
            ("pg_isready", "-h", "127.0.0.1", "-p", "5432"): FakeResult(stdout="accepting connections\n"),
        }
    )

    result = agent.run_once(config, runner=runner)

    assert result.status == "dependency_recovered"
    assert ("sudo", "systemctl", "restart", "postgresql@14-main.service") in runner.calls
    assert not any(call[0].endswith("codex") or call[0] == "codex" for call in runner.calls)


def test_run_once_does_not_commit_or_reload_when_verification_fails(tmp_path):
    config = make_config(tmp_path)
    runner = FakeRunner(
        {
            ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240"): FakeResult(
                stdout="Traceback\nRuntimeError: reply_message failed"
            ),
            ("git", "status", "--porcelain"): FakeResult(stdout=""),
            ("codex", "exec", "--color", "never", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"): FakeResult(stdout="fixed"),
            ("git", "status", "--porcelain", "--untracked-files=all"): FakeResult(stdout=" M src/linet.py\n"),
            ("python3", "-m", "py_compile", "src/linet.py"): FakeResult(returncode=1, stderr="SyntaxError"),
        }
    )

    result = agent.run_once(config, runner=runner)

    assert result.status == "verification_failed"
    assert ("git", "commit", "-m", "fix: auto-repair hoja message failure") not in runner.calls
    assert ("sudo", "systemctl", "restart", "hoja_recorder.service") not in runner.calls


def test_run_once_commits_and_restarts_after_successful_codex_and_verification(tmp_path):
    config = make_config(tmp_path)
    runner = FakeRunner(
        {
            ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240"): FakeResult(
                stdout="Traceback\nRuntimeError: reply_message failed"
            ),
            ("git", "status", "--porcelain"): FakeResult(stdout=""),
            ("codex", "exec", "--color", "never", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"): FakeResult(stdout="fixed"),
            ("git", "status", "--porcelain", "--untracked-files=all"): FakeResult(stdout=" M src/linet.py\n?? tests/test_reply_failure.py\n"),
            ("python3", "-m", "py_compile", "src/linet.py"): FakeResult(),
            ("git", "add", "src/linet.py", "tests/test_reply_failure.py"): FakeResult(),
            ("git", "commit", "-m", "fix: auto-repair hoja message failure"): FakeResult(stdout="[main abc] fix"),
            ("sudo", "systemctl", "restart", "hoja_recorder.service"): FakeResult(),
            ("systemctl", "is-active", "hoja_recorder.service"): FakeResult(stdout="active\n"),
        }
    )

    result = agent.run_once(config, runner=runner)

    assert result.status == "repaired"
    assert ("git", "add", "src/linet.py", "tests/test_reply_failure.py") in runner.calls
    assert ("git", "commit", "-m", "fix: auto-repair hoja message failure") in runner.calls
    assert ("sudo", "systemctl", "restart", "hoja_recorder.service") in runner.calls


def test_run_once_respects_signature_cooldown(tmp_path):
    config = make_config(tmp_path)
    signature = agent.extract_failure_signature("Traceback\nRuntimeError: reply_message failed")
    assert signature is not None
    config.state_dir.mkdir(parents=True)
    agent.mark_signature_seen(config.state_dir, signature.digest, now=1000)
    runner = FakeRunner(
        {
            ("journalctl", "-u", "hoja_recorder.service", "--since", "-5min", "--no-pager", "-n", "240"): FakeResult(
                stdout="Traceback\nRuntimeError: reply_message failed"
            ),
        }
    )

    result = agent.run_once(config, runner=runner, now=1100)

    assert result.status == "cooldown"
    assert not any(call[:2] == ("codex", "exec") for call in runner.calls)


def test_command_runner_reports_missing_executable_instead_of_crashing():
    runner = agent.CommandRunner()

    result = runner.run(["/definitely/missing/hoja-codex"])

    assert result.returncode == 127
    assert "No such file or directory" in result.stderr


def test_resolve_codex_bin_uses_newest_executable_fallback_when_path_is_stale(tmp_path, monkeypatch):
    older = tmp_path / "openai.chatgpt-older" / "bin" / "codex"
    newer = tmp_path / "openai.chatgpt-newer" / "bin" / "codex"
    older.parent.mkdir(parents=True)
    newer.parent.mkdir(parents=True)
    older.write_text("older", encoding="utf-8")
    newer.write_text("newer", encoding="utf-8")
    older.chmod(0o755)
    newer.chmod(0o755)
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))
    monkeypatch.setattr(shutil, "which", lambda _: None)

    resolved = agent.resolve_codex_bin(
        "codex",
        fallback_patterns=(str(tmp_path / "openai.chatgpt-*" / "bin" / "codex"),),
    )

    assert resolved == str(newer)


def test_systemd_template_runs_repo_local_agent_in_loop():
    service_path = Path("systemd/hoja-autofix-agent.service")

    text = service_path.read_text(encoding="utf-8")

    assert "WorkingDirectory=/code/hoja_dog_integrated/bot" in text
    assert "ExecStart=/usr/bin/python3 /code/hoja_dog_integrated/bot/scripts/hoja_autofix_agent.py --loop" in text
    assert (
        "Environment=PATH=/root/.vscode-server/extensions/"
        "openai.chatgpt-26.721.41059-linux-x64/bin/linux-x86_64:"
    ) in text
    assert "Environment=HOME=/root" in text
    assert "ReadWritePaths=/code/hoja_dog_integrated/bot" in text
