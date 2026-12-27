"""Lanț de fallback explicit pentru provideri LLM (v0.0.3).

Ordinea este stabilă și explicită (fără autodiscovery): OpenRouter → Groq.
Providerii neconfigurați sunt săriți; erorile retryable/indisponibilitate
trec la următorul provider. Erorile 400/401/403 duc și ele la fallback
(conform deciziei de produs: fallback automat), dar sunt logate.
"""

from __future__ import annotations

import logging

from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from providers import groq, openrouter

logger = logging.getLogger("discord_bridge.providers.fallback")

# Ordinea explicită de activare (#63): OpenRouter, apoi Groq.
PROVIDER_ORDER: tuple[str, ...] = ("openrouter", "groq")


async def _call(name: str, prompt: str) -> ProviderResponse:
    if name == "openrouter":
        return await openrouter.generate(prompt)
    if name == "groq":
        return await groq.generate(prompt)
    return ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE, provider=name)


def _should_fallback(result: ProviderResponse) -> bool:
    if result.ok:
        return False
    # Provider neconfigurat: sărim silențios la următorul.
    if result.error == PROVIDER_NOT_CONFIGURED_MESSAGE:
        return True
    # 400/401/403: conform deciziei curente, încercăm următorul provider.
    if result.status_code in (400, 401, 403):
        return True
    # 429/408/5xx/timeout/rețea/indisponibil sau status necunoscut: fallback.
    return True


async def generate(prompt: str) -> ProviderResponse:
    last: ProviderResponse | None = None
    saw_configured = False
    for name in PROVIDER_ORDER:
        result = await _call(name, prompt)
        if result.ok:
            return result
        if result.error == PROVIDER_NOT_CONFIGURED_MESSAGE:
            logger.info("Provider %s neconfigurat; sar la următorul.", name)
            last = result if last is None else last
            continue
        saw_configured = True
        last = result
        if _should_fallback(result):
            logger.warning(
                "Provider %s a eșuat (%s); încerc fallback.",
                name,
                result.status_code or "eroare",
            )
            continue
        return result

    if last is None or (not saw_configured and last.error == PROVIDER_NOT_CONFIGURED_MESSAGE):
        return ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE)
    return last


async def close_clients() -> None:
    await openrouter.close_client()
    await groq.close_client()
