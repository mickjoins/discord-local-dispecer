"""Comandă `!check` (#37, #97): health-check prin `dispatch_message`.

Afișează ordinea de fallback și starea fiecărui provider, păstrând un singur
apel `dispatch_message` (o singură consumare de cooldown, redacție și
paginare). Mesajele normale nu se schimbă.
"""

from __future__ import annotations

import logging
import time
from typing import Awaitable, Callable

from commands.dispatch import DispatchResult, dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from providers.fallback import PROVIDER_ORDER

CHECK_TITLE = "🔍 **!check — Health Check**"
FALLBACK_LABEL = {"openrouter": "OpenRouter", "groq": "Groq"}
ProviderCall = Callable[[str], Awaitable[ProviderResponse]]
ProviderCalls = dict[str, ProviderCall]


def _provider_label(name: str) -> str:
    return FALLBACK_LABEL.get(name, name)


def _fallback_order_line() -> str:
    return "🔁 Ordine fallback: " + " → ".join(_provider_label(n) for n in PROVIDER_ORDER)


async def _probe_all(
    prompt: str,
    provider_calls: ProviderCalls,
    *,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
) -> ProviderResponse:
    """Rulează `prompt` pe fiecare provider din `PROVIDER_ORDER` și raportează fiecare."""
    results: dict[str, tuple[ProviderResponse, int]] = {}

    for name in PROVIDER_ORDER:
        call = provider_calls.get(name)
        start = time.monotonic()
        if call is None:
            response = ProviderResponse(
                ok=False,
                error=PROVIDER_NOT_CONFIGURED_MESSAGE,
                provider=name,
            )
        else:
            try:
                response = await call(prompt)
            except Exception:
                response = ProviderResponse(ok=False, provider=name)
        latency_ms = int((time.monotonic() - start) * 1000)
        results[name] = (response, latency_ms)

    lines: list[str] = [CHECK_TITLE, _fallback_order_line(), ""]
    lines.append(f"⏱️ Timeout: {timeout_seconds}s")
    lines.append("")

    winner_text = ""
    for name in PROVIDER_ORDER:
        response, latency_ms = results[name]
        label = _provider_label(name)
        if response.ok:
            model_label = response.model or "necunoscut"
            lines.append(f"✅ {label}: OK ({latency_ms} ms, {model_label})")
            if not winner_text:
                winner_text = (response.text or "").strip()
        else:
            lines.append(f"❌ {label}: eșec ({latency_ms} ms)")

    lines.extend(["", "🛡️ Securitate: allowlist strict, redacție secrete, gărzi de resurse", f"   • Cooldown: {cooldown_seconds}s", f"   • Input max: {max_input_chars} caractere", "", "💬 Răspuns de test:"])
    if winner_text:
        lines.append(winner_text)

    return ProviderResponse(
        ok=True,
        text="\n".join(lines),
        provider="fallback",
        model="multi",
    )


def register(
    registry: CommandRegistry,
    *,
    provider_calls: ProviderCalls,
    cooldown: object,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
    secrets,
    logger: logging.Logger,
) -> None:
    async def handler(content: str) -> str:
        result: DispatchResult = await dispatch_message(
            "ping",
            provider_call=lambda prompt: _probe_all(
                prompt,
                provider_calls,
                cooldown_seconds=cooldown_seconds,
                max_input_chars=max_input_chars,
                timeout_seconds=timeout_seconds,
            ),
            cooldown=cooldown,
            max_input_chars=max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            extend = getattr(cooldown, "extend", None)
            if callable(extend):
                extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="check",
            handler=handler,
            description="health-check: conexiune LLM, latență, model, securitate",
        )
    )
