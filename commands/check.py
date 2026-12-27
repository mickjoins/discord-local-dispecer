"""Comandă `!check` (#37): health-check prin `dispatch_message`.

Nu duplică gărzile: cooldown, trunchiere, redactare, paginare, erori sigure și
extinderea cooldown-ului pe 429 sunt gestionate central de `dispatch_message`.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Awaitable, Callable

from commands.dispatch import DispatchResult, dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse

CHECK_TITLE = "🔍 **!check — Health Check**"
ProviderCall = Callable[[str], Awaitable[ProviderResponse]]


def _health_header(
    response: ProviderResponse,
    latency_ms: int,
    *,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
) -> str:
    provider_label = response.provider or "necunoscut"
    model_label = response.model or "necunoscut"
    return "\n".join(
        [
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
    )


def register(
    registry: CommandRegistry,
    *,
    provider_call: ProviderCall,
    cooldown: object,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
    secrets,
    logger: logging.Logger,
) -> None:
    async def timed_call(prompt: str) -> ProviderResponse:
        start = time.monotonic()
        response = await provider_call(prompt)
        latency_ms = int((time.monotonic() - start) * 1000)
        if not response.ok:
            return response
        header = _health_header(
            response,
            latency_ms,
            cooldown_seconds=cooldown_seconds,
            max_input_chars=max_input_chars,
            timeout_seconds=timeout_seconds,
        )
        return replace(response, text=f"{header}\n{response.text}")

    async def handler(content: str) -> str:
        # Header-ul + răspunsul de test trec împreună prin redacție și paginare.
        result: DispatchResult = await dispatch_message(
            "ping",
            provider_call=timed_call,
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
