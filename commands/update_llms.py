"""Comanda `!update-llms` (#105): verifică modelele live și actualizează doar modelul din `.env`.

Nu atinge niciodată cheile API sau alte linii din configurare; pe erori de
catalog lasă fișierele intacte. Rulează prin `dispatch_message` (cooldown,
redacție, paginare), iar accesul e limitat de allowlist-ul de la intrare.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

import httpx

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse
from providers.groq import DEFAULT_FALLBACK_MODELS, ENV_FILE as GROQ_ENV
from providers.openrouter import DEFAULT_FREE_MODELS, ENV_FILE as OPENROUTER_ENV
from security.env import read_env_values
from security.redaction import SecretRegistry, redact_exception

GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
CATALOG_TIMEOUT_SECONDS = 10.0
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")

Catalog = list[dict]


async def fetch_catalog(
    url: str,
    *,
    api_key: str = "",
    client: httpx.AsyncClient | None = None,
    timeout: float = CATALOG_TIMEOUT_SECONDS,
) -> Catalog | None:
    """Returnează lista de modele din catalogul live, sau None dacă e indisponibil."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    try:
        response = await client.get(url, headers=headers)
        if response.status_code != 200:
            return None
        data = response.json().get("data")
        if not isinstance(data, list):
            return None
        return [item for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)]
    except Exception:
        return None
    finally:
        if owns_client:
            await client.aclose()


def _is_chat_model(item: dict) -> bool:
    if item.get("active") is False:
        return False
    name = str(item.get("id", "")).lower()
    for bad in ("whisper", "tts", "orpheus", "guard"):
        if bad in name:
            return False
    return True


def _choose_model(ids: Catalog, queue: tuple[str, ...], *, free_only: bool) -> str | None:
    """Alege primul model din coada statică prezent în catalog, altfel primul valid."""
    chat_ids = [item for item in ids if _is_chat_model(item)]
    available = {item["id"] for item in chat_ids}
    for name in queue:
        if name in available:
            return name
    for item in chat_ids:
        name = item["id"]
        if not free_only or name.endswith(":free"):
            return name
    return None


def update_model_in_env(env_path: Path, model_key: str, new_model: str) -> bool:
    """Înlocuiește doar linia modelului; păstrează cheile și restul fișierului intacte."""
    if not MODEL_ID_RE.fullmatch(new_model):
        return False
    raw = env_path.read_text(encoding="utf-8")
    had_trailing_newline = raw.endswith("\n")
    lines = raw.splitlines(keepends=True)
    prefix = f"{model_key}="
    export_prefix = f"export {prefix}"
    replaced = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(prefix) or stripped.startswith(export_prefix):
            ending = "\n" if line.endswith("\n") else ""
            new_lines.append(f"{model_key}={new_model}" + ending)
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        new_lines.append(f"{model_key}={new_model}\n")
    content = "".join(new_lines)
    if not content.endswith("\n"):
        content += "\n"
    tmp_fd, tmp_name = tempfile.mkstemp(dir=str(env_path.parent), prefix=f".{env_path.name}.")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, env_path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return True


async def _update_provider(
    label: str,
    *,
    env_path: Path,
    api_key: str,
    model_key: str,
    queue: tuple[str, ...],
    url: str,
    client: httpx.AsyncClient | None,
    free_only: bool,
) -> str:
    if not api_key:
        return f"   • {label}: neconfigurat (cheie lipsă)"
    catalog = await fetch_catalog(url, api_key=api_key, client=client)
    if catalog is None:
        return f"   • {label}: catalog indisponibil (configurația nu a fost modificată)"
    current = (read_env_values(env_path).get(model_key) or "").strip() or queue[0]
    current_item = next((item for item in catalog if item["id"] == current), None)
    if current_item is not None and _is_chat_model(current_item):
        return f"   • {label}: {current} — valid"
    replacement = _choose_model(catalog, queue, free_only=free_only)
    if replacement is None or not update_model_in_env(env_path, model_key, replacement):
        return f"   • {label}: {current} deprecat, niciun model valid găsit (config neschimbată)"
    # Reîncarcă providerul partajat pentru a aplica noul model fără restart.
    try:
        if "groq" in str(env_path).lower():
            from providers import groq as _groq

            old_provider = _groq._shared_provider
            _groq._shared_provider = None
            if old_provider is not None and hasattr(old_provider, "aclose"):
                await old_provider.aclose()
        else:
            from providers import openrouter as _or

            old_provider = _or._shared_provider
            _or._shared_provider = None
            if old_provider is not None and hasattr(old_provider, "aclose"):
                await old_provider.aclose()
    except Exception:
        pass
    return f"   • {label}: {current} → {replacement} (actualizat)"


async def update_llms(
    *,
    groq_env: Path = GROQ_ENV,
    openrouter_env: Path = OPENROUTER_ENV,
    client: httpx.AsyncClient | None = None,
) -> ProviderResponse:
    """Verifică modelele configurate și înlocuiește doar cele deprecate."""
    groq_data = read_env_values(groq_env)
    openrouter_data = read_env_values(openrouter_env)
    lines = ["🔄 **!update-llms — Verificare modele LLM**"]
    lines.append(
        await _update_provider(
            "OpenRouter",
            env_path=openrouter_env,
            api_key=(openrouter_data.get("OPENROUTER_API_KEY") or "").strip(),
            model_key="OPENROUTER_MODEL",
            queue=DEFAULT_FREE_MODELS,
            url=OPENROUTER_MODELS_URL,
            client=client,
            free_only=True,
        )
    )
    lines.append(
        await _update_provider(
            "Groq",
            env_path=groq_env,
            api_key=(groq_data.get("GROQ_API_KEY") or "").strip(),
            model_key="GROQ_MODEL",
            queue=DEFAULT_FALLBACK_MODELS,
            url=GROQ_MODELS_URL,
            client=client,
            free_only=False,
        )
    )
    lines.append("🔑 Cheile API nu sunt modificate.")
    return ProviderResponse(ok=True, text="\n".join(lines), provider="update-llms")


def register(
    registry: CommandRegistry,
    *,
    cooldown: object,
    limits: object,
    secrets: SecretRegistry,
    logger: logging.Logger,
    groq_env: Path = GROQ_ENV,
    openrouter_env: Path = OPENROUTER_ENV,
    client: httpx.AsyncClient | None = None,
) -> None:
    async def handler(content: str) -> str:
        try:
            result = await dispatch_message(
                content,
                provider_call=lambda _prompt: update_llms(
                    groq_env=groq_env, openrouter_env=openrouter_env, client=client
                ),
                cooldown=cooldown,
                max_input_chars=limits.max_input_chars,  # type: ignore[attr-defined]
                secrets=secrets,
                logger=logger,
            )
        except Exception as exc:
            logger.error("Eroare !update-llms: %s", redact_exception(exc, secrets))
            raise
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="update-llms",
            handler=handler,
            description="verifică modelele LLM live și actualizează modelul deprecat din .env",
        )
    )
