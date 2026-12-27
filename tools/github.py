"""Tool-uri GitHub pentru agenții CLI (#107): gh/git prin argv, fără shell.

Scriptul poate fi chemat direct de OpenCode/Kilo/agy:
    python tools/github.py issue-create --title "..." --body "..."
    python tools/github.py issue-comment --number 12 --body "..."
    python tools/github.py commit-push --message "..." --path fisier.py
    python tools/github.py pr-create --title "..." --body "..."
Ieșirea e redactată înainte de a ajunge în loguri / răspuns Discord.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from security.redaction import SecretRegistry, friendly_error_message
GH_TIMEOUT_SECONDS = 60.0
logger = logging.getLogger("discord_bridge.tools.github")


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str


def _require_text(value: str, label: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{label} nu poate fi gol.")
    return text


def _repo_args(repo: str | None) -> tuple[str, ...]:
    if not repo:
        return ()
    clean = repo.strip()
    if "/" not in clean or any(ch.isspace() for ch in clean):
        raise ValueError("repo trebuie să fie de forma owner/name.")
    return ("--repo", clean)


def issue_create_args(title: str, body: str, repo: str | None = None) -> tuple[str, ...]:
    return (
        "gh", "issue", "create",
        "--title", _require_text(title, "title"),
        "--body", _require_text(body, "body"),
    ) + _repo_args(repo)


def issue_comment_args(number: int | str, body: str, repo: str | None = None) -> tuple[str, ...]:
    raw = str(number).strip()
    if not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
        raise ValueError("number trebuie să fie un număr pozitiv.")
    return ("gh", "issue", "comment", raw, "--body", _require_text(body, "body")) + _repo_args(repo)


def pr_create_args(
    title: str,
    body: str,
    *,
    base: str | None = None,
    head: str | None = None,
    repo: str | None = None,
) -> tuple[str, ...]:
    args = [
        "gh", "pr", "create",
        "--title", _require_text(title, "title"),
        "--body", _require_text(body, "body"),
    ]
    for flag, value in (("--base", base), ("--head", head)):
        if value:
            clean = _require_text(value, flag.lstrip("-"))
            if any(ch.isspace() for ch in clean):
                raise ValueError(f"{flag.lstrip('-')} conține spații.")
            args.extend((flag, clean))
    return tuple(args) + _repo_args(repo)


def commit_push_commands(
    message: str,
    paths: list[str] | tuple[str, ...],
    *,
    remote: str = "origin",
    branch: str | None = None,
    root: Path = ROOT_DIR,
) -> tuple[tuple[str, ...], ...]:
    """Construiește secvența git add → commit → push, limitată la `${root}`."""
    text = _require_text(message, "message")
    if not paths:
        raise ValueError("Cel puțin un path e obligatoriu.")
    safe_paths: list[str] = []
    base = Path(root).resolve()
    for raw in paths:
        path = Path(raw)
        if path.is_absolute():
            raise ValueError("Path-urile trebuie să fie relative la rădăcina proiectului.")
        resolved = (base / path).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError("Path în afara rădăcinii proiectului.")
        safe_paths.append(path.as_posix())
    if remote.startswith("-") or any(ch.isspace() for ch in remote):
        raise ValueError("remote invalid.")
    push = ("git", "push", remote)
    if branch:
        if branch.startswith("-") or any(ch.isspace() for ch in branch):
            raise ValueError("branch invalid.")
        push += (branch,)
    return (
        ("git", "add", "--", *safe_paths),
        ("git", "commit", "-m", text),
        push,
    )


async def run_argv(
    argv: tuple[str, ...] | list[str],
    *,
    cwd: Path = ROOT_DIR,
    timeout: float = GH_TIMEOUT_SECONDS,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Execută o singură comandă fără shell, cu timeout și redactare."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (OSError, asyncio.TimeoutError) as exc:
        logger.error("Tool %s eșuat: %s", argv[0], friendly_error_message())
        del exc
        return ToolResult(False, friendly_error_message())
    raw = (stdout + stderr).decode("utf-8", "replace").strip()
    output = secrets.redact(raw) if secrets is not None else raw
    return ToolResult(proc.returncode == 0, output or "OK")


async def run_actions(
    actions: tuple[tuple[str, ...], ...],
    *,
    cwd: Path = ROOT_DIR,
    timeout: float = GH_TIMEOUT_SECONDS,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Rulează secvențial acțiunile; se oprește la prima eșuare."""
    outputs: list[str] = []
    for argv in actions:
        result = await run_argv(argv, cwd=cwd, timeout=timeout, secrets=secrets)
        outputs.append(result.output)
        if not result.ok:
            return ToolResult(False, "\n".join(outputs))
    return ToolResult(True, "\n".join(outputs))


def _local_secrets() -> SecretRegistry:
    return SecretRegistry.from_env(
        ROOT_DIR / ".env",
        ROOT_DIR / "providers" / "groq.env",
        ROOT_DIR / "providers" / "openrouter.env",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tool-uri GitHub pentru agenții CLI.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_issue = sub.add_parser("issue-create")
    p_issue.add_argument("--title", required=True)
    p_issue.add_argument("--body", required=True)
    p_issue.add_argument("--repo")

    p_comment = sub.add_parser("issue-comment")
    p_comment.add_argument("--number", required=True)
    p_comment.add_argument("--body", required=True)
    p_comment.add_argument("--repo")

    p_pr = sub.add_parser("pr-create")
    p_pr.add_argument("--title", required=True)
    p_pr.add_argument("--body", required=True)
    p_pr.add_argument("--base")
    p_pr.add_argument("--head")
    p_pr.add_argument("--repo")

    p_commit = sub.add_parser("commit-push")
    p_commit.add_argument("--message", required=True)
    p_commit.add_argument("--path", action="append", required=True)
    p_commit.add_argument("--remote", default="origin")
    p_commit.add_argument("--branch")

    args = parser.parse_args(argv)
    secrets = _local_secrets()
    try:
        if args.action == "issue-create":
            actions = (issue_create_args(args.title, args.body, args.repo),)
        elif args.action == "issue-comment":
            actions = (issue_comment_args(args.number, args.body, args.repo),)
        elif args.action == "pr-create":
            actions = (pr_create_args(args.title, args.body, base=args.base, head=args.head, repo=args.repo),)
        else:
            actions = commit_push_commands(
                args.message, args.path, remote=args.remote, branch=args.branch
            )
    except ValueError as exc:
        print(f"⚠️ {secrets.redact(str(exc))}")
        return 2

    result = asyncio.run(run_actions(actions, secrets=secrets))
    print(result.output)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
