# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "httpx",
# ]
# ///

"""Discord Bridge · Provider Groq async (v0.0.3) — contract standardizat.

Citește ``providers/groq.env`` și ``rol_agent.info``, trimite request-uri
prin ``httpx.AsyncClient`` (cu pooling / client injectabil) și returnează
întotdeauna un ``ProviderResponse`` normalizat, fără secrete în text.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from providers.base import (  # noqa: E402
    DEFAULT_SYSTEM_PROMPT,
    PROVIDER_NOT_CONFIGURED_MESSAGE,
    ProviderResponse,
    load_system_prompt,
    max_retry_after,
)
from security.config import (  # noqa: E402
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    MIN_MAX_INPUT_CHARS,
    MIN_MAX_OUTPUT_TOKENS,
    MIN_TIMEOUT_SECONDS,
    parse_float,
    parse_int,
)
from security.env import read_env_values  # noqa: E402
from security.redaction import (  # noqa: E402
    SecretRegistry,
    configure_safe_logging,
    redact_exception,
)
from security.resource_guards import (  # noqa: E402
    RATE_LIMIT_MESSAGE,
    TIMEOUT_MESSAGE,
    ResourceLimits,
    extract_retry_after,
    safe_error_message,
)

PROVIDER_NAME = "groq"
logger = logging.getLogger("discord_bridge.providers.groq")

MAIN_ENV = ROOT_DIR / ".env"
ENV_FILE = Path(__file__).resolve().parent / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"

API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-120b"
# #66: listă de fallback Groq (free, text-only). Primul e modelul curent;
# dacă e indisponibil/ocupat/429, încercăm următoarele în ordine.
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
)


@dataclass(frozen=True)
class GroqConfig:
    api_key: str = ""
    model: str = DEFAULT_MODEL
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_env(cls, env_path: Path | str = ENV_FILE) -> "GroqConfig":
        data = read_env_values(env_path)
        return cls(
            api_key=(data.get("GROQ_API_KEY") or "").strip(),
            model=(data.get("GROQ_MODEL") or "").strip() or DEFAULT_MODEL,
            max_input_chars=parse_int(
                data.get("MAX_INPUT_CHARS"), DEFAULT_MAX_INPUT_CHARS, minimum=MIN_MAX_INPUT_CHARS
            ),
            max_output_tokens=parse_int(
                data.get("MAX_OUTPUT_TOKENS"), DEFAULT_MAX_OUTPUT_TOKENS, minimum=MIN_MAX_OUTPUT_TOKENS
            ),
            timeout_seconds=parse_float(
                data.get("TIMEOUT_SECONDS"), DEFAULT_TIMEOUT_SECONDS, minimum=MIN_TIMEOUT_SECONDS
            ),
        )


class GroqProvider:
    """Client Groq async cu ``httpx.AsyncClient`` injectabil (connection pooling)."""

    def __init__(
        self,
        config: GroqConfig | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        system_prompt: str | None = None,
        secrets: SecretRegistry | None = None,
    ) -> None:
        self.config = config or GroqConfig.from_env()
        self._client = client
        self._owns_client = client is None
        self._system_prompt = system_prompt if system_prompt is not None else load_system_prompt()
        self._secrets = secrets or SecretRegistry.from_env(MAIN_ENV, ENV_FILE)

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.config.timeout_seconds))
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _model_candidates(self) -> list[str]:
        out: list[str] = []
        for name in (self.config.model, *DEFAULT_FALLBACK_MODELS):
            if name and name not in out:
                out.append(name)
        return out

    async def generate(self, prompt: str, *, model: str | None = None, system_prompt: str | None = None) -> ProviderResponse:
        """Trimite promptul către Groq și întoarce un răspuns normalizat, fără secrete."""
        if not self.config.api_key:
            logger.error("Provider Groq ne-configurat: GROQ_API_KEY lipsește.")
            return ProviderResponse(
                ok=False,
                error=PROVIDER_NOT_CONFIGURED_MESSAGE,
                provider=PROVIDER_NAME,
            )

        model_name = (model or self.config.model).strip() or self.config.model
        truncated = (prompt or "")[: self.config.max_input_chars]
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt or self._system_prompt},
                {"role": "user", "content": truncated},
            ],
            "max_tokens": self.config.max_output_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        try:
            response = await self.client.post(API_URL, json=payload, headers=headers)
        except asyncio.CancelledError:
            raise
        except (httpx.TimeoutException, TimeoutError) as exc:
            logger.error("Timeout Groq: %s", redact_exception(exc, self._secrets))
            return ProviderResponse(
                ok=False,
                error=TIMEOUT_MESSAGE,
                provider=PROVIDER_NAME,
                model=model_name,
            )
        except Exception as exc:
            logger.error("Eroare Groq: %s", redact_exception(exc, self._secrets))
            return ProviderResponse(
                ok=False,
                error=safe_error_message(exc),
                provider=PROVIDER_NAME,
                model=model_name,
            )

        if response.status_code != 200:
            retry_after = extract_retry_after(response)
            logger.error("Groq HTTP %s (fără body în log).", response.status_code)
            return ProviderResponse(
                ok=False,
                error=safe_error_message(RuntimeError("groq_http_error"), status_code=response.status_code),
                status_code=response.status_code,
                retry_after=retry_after,
                provider=PROVIDER_NAME,
                model=model_name,
            )

        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"]
            if not isinstance(text, str):
                raise ValueError("Răspuns Groq fără conținut text")
        except Exception as exc:
            logger.error("Răspuns Groq invalid: %s", redact_exception(exc, self._secrets))
            return ProviderResponse(
                ok=False,
                error=safe_error_message(exc),
                provider=PROVIDER_NAME,
                model=model_name,
            )

        return ProviderResponse(ok=True, text=text, provider=PROVIDER_NAME, model=model_name)

    async def generate_with_fallback(self, prompt: str) -> ProviderResponse:
        """Încearcă modelul configurat, apoi fallback-urile Groq (#66)."""
        last: ProviderResponse | None = None
        retry_after: float | None = None
        for model_name in self._model_candidates():
            result = await self.generate(prompt, model=model_name)
            if result.ok:
                return result
            last = result
            retry_after = max_retry_after(retry_after, result.retry_after)
            # Nu fallback pe erori de auth/config/request (decizia e a utilizatorului).
            if result.status_code in (400, 401, 403):
                return replace(result, retry_after=retry_after)
            logger.warning(
                "Groq fallback: modelul %s a eșuat (%s); încerc următorul.",
                model_name,
                result.status_code or "eroare",
            )
        return replace(
            last or ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE, provider=PROVIDER_NAME),
            retry_after=retry_after,
        )


_shared_provider: GroqProvider | None = None


def get_provider() -> GroqProvider:
    """Provider partajat pentru connection pooling între mesaje."""
    global _shared_provider
    if _shared_provider is None:
        _shared_provider = GroqProvider()
    return _shared_provider


async def generate(prompt: str, system_prompt: str | None = None) -> ProviderResponse:
    """Entrypoint standardizat pentru agenți/comenzi."""
    provider = get_provider()
    if system_prompt is not None:
        # override prompt pentru apel direct (compat CLI/test)
        return await provider.generate(prompt, system_prompt=system_prompt)
    return await provider.generate_with_fallback(prompt)


async def close_client() -> None:
    """Închide clientul partajat la oprirea agentului."""
    global _shared_provider
    if _shared_provider is not None:
        await _shared_provider.aclose()
        _shared_provider = None


async def _cli() -> int:
    configure_safe_logging(SecretRegistry.from_env(MAIN_ENV, ENV_FILE))
    prompt = " ".join(sys.argv[1:]) or ("" if sys.stdin.isatty() else sys.stdin.read().strip())
    if not prompt:
        print("⚠️ Trimite un prompt ca argument sau pe stdin.", file=sys.stderr)
        return 2
    try:
        result = await generate(prompt)
    finally:
        await close_client()
    if result.ok:
        print(result.text)
        return 0
    print(result.error or "⚠️ Eroare temporară.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli()))
