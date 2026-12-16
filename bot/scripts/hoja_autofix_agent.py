#!/usr/bin/env python3
from __future__ import annotations

import argparse
import dataclasses
from dataclasses import dataclass
import glob
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import time
from typing import Iterable, Sequence


DEFAULT_REPO_ROOT = Path("/code/hoja_dog_integrated/bot")
DEFAULT_SERVICE_NAME = "hoja_recorder.service"
DEFAULT_DATABASE_SERVICE_NAME = "postgresql@14-main.service"
DEFAULT_STATE_DIR = DEFAULT_REPO_ROOT / ".autofix_state"
DEFAULT_RUN_DIR = DEFAULT_REPO_ROOT / ".autofix_runs"
DEFAULT_CODEX_FALLBACK_PATTERNS = (
    "/root/.nvm/versions/node/*/bin/codex",
    "/root/.vscode-server/extensions/openai.chatgpt-*/bin/linux-x86_64/codex",
)
DEFAULT_VERIFICATION_COMMANDS = (
    ("python3", "-m", "py_compile", "src/linet.py", "src/myGeo.py", "src/myHuggin.py", "src/myPostCrawl.py", "src/mypsdb.py"),
    ("python3", "-m", "pytest", "-q", "test_group_commands.py", "test_super_bad_warning.py", "tests/test_google_low_reviews_pipeline.py"),
)


@dataclass(frozen=True)
class AutofixConfig:
    repo_root: Path = DEFAULT_REPO_ROOT
    state_dir: Path = DEFAULT_STATE_DIR
    run_dir: Path = DEFAULT_RUN_DIR
    allowed_repo_root: Path = DEFAULT_REPO_ROOT
    service_name: str = DEFAULT_SERVICE_NAME
    database_service_name: str = DEFAULT_DATABASE_SERVICE_NAME
    cooldown_seconds: int = 3600
    dry_run: bool = False
    codex_bin: str = "codex"
    verification_commands: tuple[tuple[str, ...], ...] = DEFAULT_VERIFICATION_COMMANDS
    journal_since: str = "-5min"
    journal_lines: int = 240
    codex_timeout_seconds: int = 1800


@dataclass(frozen=True)
class FailureSignature:
    kind: str
    summary: str
    digest: str


@dataclass(frozen=True)
class AutofixResult:
    status: str
    detail: str = ""
    signature: str = ""
    run_dir: str = ""


class CommandRunner:
    def run(self, cmd: Sequence[str], cwd: Path | None = None, input_text: str | None = None, timeout: int | None = None):
        try:
            return subprocess.run(
                list(cmd),
                cwd=str(cwd) if cwd else None,
                input=input_text,
                text=True,
                capture_output=True,
                check=False,
                timeout=timeout,
            )
        except OSError as err:
            return subprocess.CompletedProcess(list(cmd), 127, stdout="", stderr=str(err))


def replace_config(config: AutofixConfig, **overrides) -> AutofixConfig:
    return dataclasses.replace(config, **overrides)


def validate_repo_scope(repo_root: Path, allowed_repo_root: Path = DEFAULT_REPO_ROOT) -> Path:
    repo = repo_root.resolve()
    allowed = allowed_repo_root.resolve()
    if repo != allowed:
        raise ValueError(f"autofix repo_root must be exactly {allowed}, got {repo}")
    return repo


def resolve_codex_bin(codex_bin: str, fallback_patterns: Sequence[str] = DEFAULT_CODEX_FALLBACK_PATTERNS) -> str:
    configured = str(codex_bin or "codex").strip() or "codex"
    if shutil.which(configured):
        return configured

    candidates = []
    for pattern in fallback_patterns:
        for path in glob.glob(pattern):
            candidate = Path(path)
            if candidate.is_file() and os.access(candidate, os.X_OK):
                candidates.append(candidate)
    if not candidates:
        return configured
    return str(max(candidates, key=lambda path: path.stat().st_mtime))


def extract_failure_signature(log_text: str) -> FailureSignature | None:
    lines = [line.strip() for line in str(log_text or "").splitlines() if line.strip()]
    if not lines:
        return None

    failure_markers = ("Traceback", "Exception", "Error", "failed", "FAILED")
    if not any(any(marker in line for marker in failure_markers) for line in lines):
        return None

    summary = ""
    for line in reversed(lines):
        clean = line.split("]:", 1)[-1].strip() if "]:" in line else line
        if any(token in clean for token in ("Error:", "Exception:", "RuntimeError:", "ValueError:", "TypeError:", "Traceback", "failed")):
            summary = clean
            break
    if not summary:
        summary = lines[-1]

    kind = "traceback" if any("Traceback" in line for line in lines) else "failure"
    normalized = "\n".join(lines[-20:])
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return FailureSignature(kind=kind, summary=summary[-240:], digest=digest)


def signature_path(state_dir: Path, digest: str) -> Path:
    return state_dir / f"{digest}.json"


def mark_signature_seen(state_dir: Path, digest: str, now: float | None = None) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    payload = {"last_seen": float(time.time() if now is None else now)}
    signature_path(state_dir, digest).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def is_signature_in_cooldown(state_dir: Path, digest: str, cooldown_seconds: int, now: float | None = None) -> bool:
    path = signature_path(state_dir, digest)
    if not path.exists():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        last_seen = float(payload.get("last_seen", 0))
    except Exception:
        return False
    return (float(time.time() if now is None else now) - last_seen) < cooldown_seconds


def collect_recent_journal(config: AutofixConfig, runner: CommandRunner) -> str:
    cmd = [
        "journalctl",
        "-u",
        config.service_name,
        "--since",
        config.journal_since,
        "--no-pager",
        "-n",
        str(config.journal_lines),
    ]
    result = runner.run(cmd)
    return (getattr(result, "stdout", "") or "") + ("\n" + getattr(result, "stderr", "") if getattr(result, "stderr", "") else "")


def is_local_postgres_connection_refused(log_text: str) -> bool:
    text = str(log_text or "")
    return (
        "psycopg2.OperationalError" in text
        and 'connection to server at "127.0.0.1", port 5432 failed: Connection refused' in text
    )


def recover_local_postgres(config: AutofixConfig, runner: CommandRunner) -> bool:
    restart = runner.run(["sudo", "systemctl", "restart", config.database_service_name])
    if getattr(restart, "returncode", 0) != 0:
        return False
    ready = runner.run(["pg_isready", "-h", "127.0.0.1", "-p", "5432"])
    return getattr(ready, "returncode", 0) == 0


def changed_paths_from_status(status_text: str) -> list[str]:
    paths: list[str] = []
    for line in str(status_text or "").splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        if path:
            paths.append(path)
    return sorted(dict.fromkeys(paths))


def validate_changed_paths(repo_root: Path, paths: Iterable[str]) -> list[str]:
    valid: list[str] = []
    repo = repo_root.resolve()
    for raw_path in paths:
        if Path(raw_path).is_absolute() or raw_path.startswith("../") or "/../" in raw_path:
            raise ValueError(f"unsafe changed path: {raw_path}")
        resolved = (repo / raw_path).resolve()
        if repo not in (resolved, *resolved.parents):
            raise ValueError(f"changed path escapes repo: {raw_path}")
        valid.append(raw_path)
    return valid


def build_codex_prompt(signature: FailureSignature, journal_text: str, run_dir: Path) -> str:
    return (
        "You are repairing the Hoja LINE bot repository.\n"
        "Hard limits:\n"
        "- Only edit files inside /code/hoja_dog_integrated/bot.\n"
        "- Do not edit /etc, systemd, nginx, credentials, database data, or files outside the repo.\n"
        "- Do not run destructive git commands such as reset --hard or checkout --.\n"
        "- Use TDD: add or update a focused test first, then implement the smallest fix.\n"
        "- Keep changes scoped to the failure below.\n\n"
        f"Failure signature: {signature.summary}\n"
        f"Diagnostic run directory: {run_dir}\n\n"
        "Recent service log:\n"
        f"{journal_text[-12000:]}\n\n"
        "After editing, leave the repository ready for the outer agent to run tests and commit.\n"
    )


def write_diagnostics(run_dir: Path, signature: FailureSignature, journal_text: str) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "journal.txt").write_text(journal_text, encoding="utf-8")
    (run_dir / "signature.json").write_text(json.dumps(dataclasses.asdict(signature), ensure_ascii=False, indent=2), encoding="utf-8")


def run_once(config: AutofixConfig, runner: CommandRunner | None = None, now: float | None = None) -> AutofixResult:
    runner = runner or CommandRunner()
    repo_root = validate_repo_scope(config.repo_root, config.allowed_repo_root)

    journal_text = collect_recent_journal(config, runner)
    signature = extract_failure_signature(journal_text)
    if not signature:
        return AutofixResult(status="no_failure")

    if is_signature_in_cooldown(config.state_dir, signature.digest, config.cooldown_seconds, now=now):
        return AutofixResult(status="cooldown", signature=signature.digest)

    if is_local_postgres_connection_refused(journal_text) and recover_local_postgres(config, runner):
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="dependency_recovered", signature=signature.digest)

    pre_status = runner.run(["git", "status", "--porcelain"], cwd=repo_root)
    if getattr(pre_status, "returncode", 0) != 0:
        return AutofixResult(status="git_status_failed", detail=getattr(pre_status, "stderr", ""), signature=signature.digest)
    if str(getattr(pre_status, "stdout", "") or "").strip():
        return AutofixResult(status="dirty_worktree", detail=getattr(pre_status, "stdout", ""), signature=signature.digest)

    run_dir = config.run_dir / f"{int(time.time() if now is None else now)}-{signature.digest}"
    write_diagnostics(run_dir, signature, journal_text)
    prompt = build_codex_prompt(signature, journal_text, run_dir)

    if config.dry_run:
        return AutofixResult(status="dry_run", signature=signature.digest, run_dir=str(run_dir))

    codex_result = runner.run(
        [resolve_codex_bin(config.codex_bin), "exec", "--color", "never", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"],
        cwd=repo_root,
        input_text=prompt,
        timeout=config.codex_timeout_seconds,
    )
    (run_dir / "codex_stdout.txt").write_text(getattr(codex_result, "stdout", "") or "", encoding="utf-8")
    (run_dir / "codex_stderr.txt").write_text(getattr(codex_result, "stderr", "") or "", encoding="utf-8")
    if getattr(codex_result, "returncode", 0) != 0:
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="codex_failed", detail=getattr(codex_result, "stderr", ""), signature=signature.digest, run_dir=str(run_dir))

    post_status = runner.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo_root)
    changed_paths = validate_changed_paths(repo_root, changed_paths_from_status(getattr(post_status, "stdout", "")))
    if not changed_paths:
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="no_changes", signature=signature.digest, run_dir=str(run_dir))

    for command in config.verification_commands:
        verification = runner.run(list(command), cwd=repo_root)
        if getattr(verification, "returncode", 0) != 0:
            (run_dir / "verification_failed.txt").write_text(
                "COMMAND: "
                + " ".join(command)
                + "\n\nSTDOUT:\n"
                + (getattr(verification, "stdout", "") or "")
                + "\n\nSTDERR:\n"
                + (getattr(verification, "stderr", "") or ""),
                encoding="utf-8",
            )
            mark_signature_seen(config.state_dir, signature.digest, now=now)
            return AutofixResult(status="verification_failed", detail=" ".join(command), signature=signature.digest, run_dir=str(run_dir))

    runner.run(["git", "add", *changed_paths], cwd=repo_root)
    commit = runner.run(["git", "commit", "-m", "fix: auto-repair hoja message failure"], cwd=repo_root)
    if getattr(commit, "returncode", 0) != 0:
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="commit_failed", detail=getattr(commit, "stderr", ""), signature=signature.digest, run_dir=str(run_dir))

    restart = runner.run(["sudo", "systemctl", "restart", config.service_name])
    if getattr(restart, "returncode", 0) != 0:
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="restart_failed", detail=getattr(restart, "stderr", ""), signature=signature.digest, run_dir=str(run_dir))

    active = runner.run(["systemctl", "is-active", config.service_name])
    if getattr(active, "returncode", 0) != 0 or "active" not in str(getattr(active, "stdout", "") or ""):
        mark_signature_seen(config.state_dir, signature.digest, now=now)
        return AutofixResult(status="service_inactive", detail=getattr(active, "stdout", ""), signature=signature.digest, run_dir=str(run_dir))

    mark_signature_seen(config.state_dir, signature.digest, now=now)
    return AutofixResult(status="repaired", signature=signature.digest, run_dir=str(run_dir))


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Guarded Codex autofix agent for Hoja LINE bot failures")
    parser.add_argument("--repo-root", default=str(DEFAULT_REPO_ROOT))
    parser.add_argument("--service-name", default=DEFAULT_SERVICE_NAME)
    parser.add_argument("--database-service-name", default=DEFAULT_DATABASE_SERVICE_NAME)
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    parser.add_argument("--run-dir", default=str(DEFAULT_RUN_DIR))
    parser.add_argument("--cooldown-seconds", type=int, default=3600)
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--codex-bin", default="codex")
    return parser


def config_from_args(args: argparse.Namespace) -> AutofixConfig:
    return AutofixConfig(
        repo_root=Path(args.repo_root),
        allowed_repo_root=DEFAULT_REPO_ROOT,
        state_dir=Path(args.state_dir),
        run_dir=Path(args.run_dir),
        service_name=args.service_name,
        database_service_name=args.database_service_name,
        cooldown_seconds=args.cooldown_seconds,
        dry_run=args.dry_run,
        codex_bin=args.codex_bin,
    )


def main() -> int:
    args = build_arg_parser().parse_args()
    config = config_from_args(args)
    while True:
        result = run_once(config)
        print(json.dumps(dataclasses.asdict(result), ensure_ascii=False), flush=True)
        if not args.loop:
            return 0 if result.status not in {"codex_failed", "verification_failed", "commit_failed", "restart_failed", "service_inactive"} else 1
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
