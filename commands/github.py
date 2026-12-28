"""Comandă `!github` (#111): rulează agy pe pi4 pentru operațiuni GitHub."""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse
from security.redaction import SecretRegistry, friendly_error_message, redact_exception
from security.resource_guards import Cooldown, ResourceLimits, truncate_input

ROOT_DIR = Path(__file__).resolve().parent.parent


async def run_agy(prompt: str, *, secrets: SecretRegistry, logger: logging.Logger, timeout: float = 300.0) -> ProviderResponse:
    agy = shutil.which("agy")
    if not agy:
        return ProviderResponse(ok=False, error="agy nu este instalat")
    try:
        proc = await asyncio.create_subprocess_exec(
            agy,
            "-p",
            prompt + " Execute directly without asking for confirmation.",
            "--dangerously-skip-permissions",
            "--mode",
            "auto",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(ROOT_DIR),
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return ProviderResponse(ok=False, error="timeout")
    except OSError as exc:
        logger.error("Eroare la pornirea agy: %s", redact_exception(exc, secrets))
        return ProviderResponse(ok=False, error=friendly_error_message())

    out = secrets.redact((stdout or b"").decode("utf-8", "replace").strip())
    if proc.returncode != 0:
        err = secrets.redact((stderr or b"").decode("utf-8", "replace").strip())
        logger.error("agy exit %s: %s", proc.returncode, err)
        return ProviderResponse(ok=False, error=f"agy a eșuat (code {proc.returncode})")
    return ProviderResponse(ok=True, text=out or "(fără output)", provider="agy")


def register(
    registry: CommandRegistry,
    *,
    logger: logging.Logger,
    secrets: SecretRegistry,
    cooldown: Cooldown,
    limits: ResourceLimits,
    dispatch=dispatch_message,
) -> None:
    async def handler(content: str) -> str:
        prompt = content[len("!github"):].strip() if content.lower().startswith("!github") else content.strip()
        if not prompt:
            return "⚠️ Folosire: `!github <prompt>`"
        if not shutil.which("agy"):
            return "⚠️ agy nu este instalat pe pi4."

        async def provider_call(raw_prompt: str) -> ProviderResponse:
            text, _ = truncate_input(raw_prompt.strip(), limits.max_input_chars)
            return await run_agy(text, secrets=secrets, logger=logger, timeout=float(limits.timeout_seconds or 300))

        result = await dispatch(
            prompt,
            provider_call=provider_call,
            cooldown=cooldown,
            max_input_chars=limits.max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            cooldown.extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(Command(name="github", handler=handler, description="Rulează agy pentru operațiuni GitHub."))
