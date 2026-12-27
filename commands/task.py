"""Comanda `!task` (#107): rulează promptul de pe Discord prin OpenCode.

Primul provider din lanțul de fallback OpenCode → Kilo → agy (#106).
Tool-urile GitHub sunt expuse în `tools/github.py` și apelate de agent prin
`python tools/github.py ...` (gh/git cu argv validat, fără shell).
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Awaitable, Callable

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse
from security.redaction import SecretRegistry, friendly_error_message
from security.resource_guards import Cooldown, ResourceLimits, truncate_input

ROOT_DIR = Path(__file__).resolve().parent.parent
TASK_TIMEOUT_SECONDS = 300.0
RATE_LIMIT_MARKERS = (
    "daily limit", "quota exceeded", "rate limit exceeded", "usage limit", "limit reached",
)

TASK_INSTRUCTIONS = (
    "Ai la dispoziție tool-ul local `python tools/github.py` pentru acțiuni GitHub "
    "(doar când utilizatorul le cere explicit):\n"
    "  issue-create --title \"...\" --body \"...\" [--repo owner/name]\n"
    "  issue-comment --number <n> --body \"...\" [--repo owner/name]\n"
    "  commit-push --message \"...\" --path <fișier> [--path <fișier> ...]\n"
    "  pr-create --title \"...\" --body \"...\" [--base main] [--head <branch>]\n"
    "Lucrează doar în directorul proiectului; nu afișa chei, tokeni sau alte secrete."
)

TaskProvider = Callable[[str], Awaitable[ProviderResponse]]


def find_opencode() -> str | None:
    """Găsește binarul OpenCode în PATH sau în locația instalată de #104."""
    candidates = ("opencode", str(Path.home() / ".opencode" / "bin" / "opencode"))
    for candidate in candidates:
        if shutil.which(candidate) or (
            Path(candidate).is_file() and os.access(candidate, os.X_OK)
        ):
            return candidate
    return None


def build_task_prompt(user_prompt: str, role_text: str = "", max_input_chars: int = 8000) -> str:
    """Asamblează rolul + instrucțiunile tool-urilor + cererea (trunchiată)."""
    prompt, _ = truncate_input(user_prompt.strip(), max_input_chars)
    parts = [part.strip() for part in (role_text, TASK_INSTRUCTIONS) if part and part.strip()]
    parts.append(f"Cerere: {prompt}")
    return "\n\n".join(parts)


def task_env() -> dict[str, str]:
    """PATH cu CLI-urile locale + cache/data în proiect (ProtectHome=read-only)."""
    env = os.environ.copy()
    home = Path.home()
    extra_paths = (home / ".local" / "bin", home / ".opencode" / "bin", home / ".kilo" / "bin")
    env["PATH"] = ":".join(str(path) for path in extra_paths) + ":" + env.get("PATH", "")
    env["XDG_CACHE_HOME"] = str(ROOT_DIR / ".opencode-cache")
    env["XDG_DATA_HOME"] = str(ROOT_DIR / ".opencode-data")
    return env


async def run_opencode(
    prompt: str,
    *,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
) -> ProviderResponse:
    """Invocă `opencode run --auto` fără shell, cu timeout și răspuns redactat."""
    binary = find_opencode()
    if not binary:
        return ProviderResponse(ok=False, error="opencode nu este instalat")
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "run", "--auto", prompt,
            cwd=cwd,
            env=env if env is not None else task_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (OSError, asyncio.TimeoutError):
        return ProviderResponse(ok=False, error=friendly_error_message())

    raw = (stdout + stderr).decode("utf-8", "replace").strip()
    text = secrets.redact(raw) if secrets is not None else raw
    if proc.returncode != 0:
        # Semnal curat pentru fallback-ul #108 (Kilo) la limită zilnică.
        if any(marker in text.lower() for marker in RATE_LIMIT_MARKERS):
            return ProviderResponse(ok=False, error="rate-limit", status_code=429)
        return ProviderResponse(ok=False, error=text[:200] or friendly_error_message())
    return ProviderResponse(
        ok=True,
        text=text or "✅ Task finalizat (fără output).",
        provider="opencode",
    )


def register(
    registry: CommandRegistry,
    *,
    role_text: str = "",
    provider_call: TaskProvider | None = None,
    cooldown: Cooldown,
    limits: ResourceLimits,
    secrets: SecretRegistry,
    logger: logging.Logger,
    dispatch: Callable = dispatch_message,
) -> None:
    call = provider_call or run_opencode

    async def handler(content: str) -> str:
        parts = content.split(None, 1)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        if not prompt:
            return "⚠️ Folosește `!task <cerere>`, ex: `!task creează un issue pentru bugul X`."

        async def task_provider(raw_prompt: str) -> ProviderResponse:
            built = build_task_prompt(raw_prompt, role_text, limits.max_input_chars)
            return await call(built)

        result = await dispatch(
            prompt,
            provider_call=task_provider,
            cooldown=cooldown,
            max_input_chars=limits.max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            cooldown.extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="task",
            handler=handler,
            description="rulează o cerere prin OpenCode + tool-uri GitHub (tools/github.py)",
        )
    )
