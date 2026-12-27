"""Comandă `!check` pentru Discord Bridge.

Health-check real prin lanțul de provideri (OpenRouter → Groq), cu latență,
model/provider activ și confirmarea regulilor de securitate active.

Trece prin aceleași gărzi cooldown / trunchiere / redacție ca fluxul normal.
"""

from __future__ import annotations

import time

from commands.registry import Command, CommandRegistry
from commands.dispatch import split_for_discord
from providers.base import ProviderResponse
from providers.fallback import generate as groq_generate
from security.redaction import friendly_error_message
from security.resource_guards import (
    RATE_LIMIT_MESSAGE,
    Cooldown,
    truncate_input,
)

CHECK_TITLE = "🔍 **!check — Health Check**"


def _safe_provider_error(error: str | None, status_code: int | None) -> str:
    if status_code == 429:
        return RATE_LIMIT_MESSAGE
    return friendly_error_message()


def register(
    registry: CommandRegistry,
    *,
    cooldown: Cooldown,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
    secrets,
    logger,
) -> None:
    async def handler(content: str) -> str:
        # ── Cooldown (aceeași gardă ca dispatch_message) ──
        allow = getattr(cooldown, "allow", None)
        if not callable(allow) or not allow():
            return ""

        # ── Trunchiere input ("ping" e scurt, dar aplicăm pentru consistență) ──
        truncated, _ = truncate_input("ping", max_input_chars)

        # ── Apel provider (fallback OpenRouter → Groq) cu latență ──
        start = time.monotonic()
        response: ProviderResponse = await groq_generate(truncated)
        latency_ms = int((time.monotonic() - start) * 1000)

        if response.ok:
            text = secrets.redact((response.text or "").strip())
            chunks = split_for_discord(text) or (friendly_error_message(),)
            provider_label = getattr(response, "provider", "") or "necunoscut"
            model_label = getattr(response, "model", "") or "necunoscut"
            lines = [
                CHECK_TITLE,
                f"✅ Conexiune LLM: OK ({provider_label})",
                f"⏱️ Latență: {latency_ms} ms",
                f"🤖 Model: {model_label}",
                "🛡️ Securitate: allowlist strict, redacție secrete, gărzi de resurse",
                f"   • Cooldown: {cooldown_seconds}s",
                f"   • Input max: {max_input_chars} caractere",
                f"   • Timeout: {timeout_seconds}s",
                "",
                "💬 Răspuns de test:",
            ]
            lines.extend(chunks)
            return "\n".join(lines)

        # ── Eroare: mesaj sigur + extend cooldown pe 429 ──
        status_code = getattr(response, "status_code", None)
        retry_after = getattr(response, "retry_after", None)
        if isinstance(retry_after, (int, float)):
            cooldown.extend(retry_after)
        logger.error("Eroare !check: %s", secrets.redact(str(response.error or "necunoscută")))
        return _safe_provider_error(
            response.error if isinstance(response.error, str) else None, status_code
        )

    registry.register(
        Command(
            name="check",
            handler=handler,
            description="health-check: conexiune LLM, latență, model, securitate",
        )
    )
