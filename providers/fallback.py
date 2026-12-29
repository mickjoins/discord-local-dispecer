"""Lanț de fallback explicit pentru provideri LLM (v0.0.3).

Ordinea este stabilă și explicită (fără autodiscovery): OpenRouter → Groq.
Providerii neconfigurați sunt săriți; erorile retryable/indisponibilitate
trec la următorul provider. Erorile 400/401/403 duc și ele la fallback
(conform deciziei de produs: fallback automat), dar sunt logate.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse, max_retry_after
from providers import groq, openrouter
from providers.groq import GroqConfig, ENV_FILE as GROQ_ENV
from providers.openrouter import OpenRouterConfig, ENV_FILE as OPENROUTER_ENV
from security.config import DEFAULT_TIMEOUT_SECONDS
from security.resource_guards import TIMEOUT_MESSAGE

logger = logging.getLogger("discord_bridge.providers.fallback")

# Ordinea explicită de activare (#63): OpenRouter, apoi Groq.
PROVIDER_ORDER: tuple[str, ...] = ("openrouter", "groq")
# Buget global pentru tot lanțul (cozi de modele incluse, #132).
FALLBACK_BUDGET_SECONDS = max(2 * DEFAULT_TIMEOUT_SECONDS, 30)


async def _call(name: str, prompt: str) -> ProviderResponse:
    if name == "openrouter":
        return await openrouter.generate(prompt)
    if name == "groq":
        return await groq.generate(prompt)
    return ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE, provider=name)


async def generate(prompt: str, *, budget_seconds: float | None = None) -> ProviderResponse:
    """Rulează lanțul OpenRouter → Groq sub un deadline global (#132, #175)."""
    if budget_seconds is None:
        or_cfg = OpenRouterConfig.from_env(OPENROUTER_ENV)
        groq_cfg = GroqConfig.from_env(GROQ_ENV)
        budget_seconds = max(2 * or_cfg.timeout_seconds, 2 * groq_cfg.timeout_seconds, 30.0)
    try:
        return await asyncio.wait_for(_generate(prompt), timeout=budget_seconds)
    except asyncio.TimeoutError:
        logger.warning("Buget global de %ss depășit pe lanțul LLM.", budget_seconds)
        return ProviderResponse(ok=False, error=TIMEOUT_MESSAGE, status_code=408, provider="fallback")


async def _generate(prompt: str) -> ProviderResponse:
    last: ProviderResponse | None = None
    retry_after: float | None = None
    saw_configured = False
    for name in PROVIDER_ORDER:
        result = await _call(name, prompt)
        if result.ok:
            return result
        if result.error == PROVIDER_NOT_CONFIGURED_MESSAGE:
            logger.info("Provider %s neconfigurat; sar la următorul.", name)
            if last is None:
                last = result
            continue
        saw_configured = True
        last = result
        retry_after = max_retry_after(retry_after, result.retry_after)
        logger.warning(
            "Provider %s a eșuat (%s); încerc fallback.",
            name,
            result.status_code or "eroare",
        )

    if last is None or (not saw_configured and last.error == PROVIDER_NOT_CONFIGURED_MESSAGE):
        return ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE)
    return replace(last, retry_after=retry_after)


async def close_clients() -> None:
    await openrouter.close_client()
    await groq.close_client()
