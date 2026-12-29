"""Teste unitare pentru provider-ul OpenRouter async (#63). Fără rețea/secrete reale."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import httpx

from providers.openrouter import (
    API_URL,
    DEFAULT_FREE_MODELS,
    DEFAULT_MODEL,
    OpenRouterConfig,
    OpenRouterProvider,
)
from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from security.redaction import REDACTED
from security.resource_guards import RATE_LIMIT_MESSAGE, TIMEOUT_MESSAGE

FAKE_KEY = "sk-or-v1-FAKEKEY123456789012345678901234"
FAKE_TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"
MISSING_ROLE = Path(__file__).resolve().parent / "missing_rol_agent.info"


class OpenRouterProviderTests(unittest.IsolatedAsyncioTestCase):
    def _provider(self, handler, *, config: OpenRouterConfig | None = None):
        cfg = config or OpenRouterConfig(api_key=FAKE_KEY, max_input_chars=50, max_output_tokens=128)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return OpenRouterProvider(cfg, client=client, system_prompt="Ești dispecer tehnic.")

    async def test_successful_response_uses_model_role_and_token_limit(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content)
            captured["auth"] = request.headers.get("authorization")
            captured["title"] = request.headers.get("x-title")
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Salut din OpenRouter."}}]},
            )

        provider = self._provider(handler)
        result = await provider.generate("Ce faci?")
        await provider.aclose()

        self.assertTrue(result.ok)
        self.assertEqual(result.text, "Salut din OpenRouter.")
        self.assertEqual(result.provider, "openrouter")
        self.assertEqual(result.model, DEFAULT_MODEL)
        self.assertEqual(captured["url"], API_URL)
        self.assertEqual(captured["auth"], f"Bearer {FAKE_KEY}")
        self.assertEqual(captured["title"], "Discord Bridge")
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertEqual(body["max_tokens"], 128)
        self.assertEqual(body["messages"][0]["content"], "Ești dispecer tehnic.")
        self.assertEqual(body["messages"][1]["content"], "Ce faci?")

    async def test_max_input_chars_truncates_prompt(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        provider = self._provider(handler)
        result = await provider.generate("x" * 200)
        await provider.aclose()
        self.assertTrue(result.ok)
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(len(body["messages"][1]["content"]), 50)

    async def test_rate_limit_429_returns_friendly_message_and_retry_after(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429,
                headers={"retry-after": "5"},
                text=f"Rate limit exceeded for {FAKE_KEY} and {FAKE_TOKEN}",
            )

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, RATE_LIMIT_MESSAGE)
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.retry_after, 5.0)
        self.assertEqual(result.provider, "openrouter")
        self.assertNotIn(FAKE_KEY, result.error or "")

    async def test_timeout_and_network_error_are_safe(self) -> None:
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout(f"timeout using {FAKE_KEY}", request=request)

        def net_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"connect error {FAKE_KEY}", request=request)

        for handler in (timeout_handler, net_handler):
            provider = self._provider(handler)
            result = await provider.generate("test")
            await provider.aclose()
            self.assertFalse(result.ok)
            self.assertNotIn(FAKE_KEY, result.error or "")
            self.assertIn("⚠️", result.error or "")

        provider = self._provider(timeout_handler)
        result = await provider.generate("test")
        await provider.aclose()
        self.assertEqual(result.error, TIMEOUT_MESSAGE)

    async def test_unauthorized_error_never_leaks_key(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text=f"Invalid key {FAKE_KEY}")

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 401)
        self.assertNotIn(FAKE_KEY, result.error or "")
        self.assertNotIn("Invalid key", result.error or "")

    async def test_missing_key_returns_safe_not_configured(self) -> None:
        provider = self._provider(lambda r: httpx.Response(200))
        provider.config = OpenRouterConfig(api_key="")
        result = await provider.generate("test")
        await provider.aclose()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, PROVIDER_NOT_CONFIGURED_MESSAGE)
        self.assertEqual(result.provider, "openrouter")

    async def test_from_env_reads_local_settings(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "openrouter.env"
            env.write_text(
                f"OPENROUTER_API_KEY={FAKE_KEY}\nOPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct:free\n"
                "MAX_INPUT_CHARS=1234\nMAX_OUTPUT_TOKENS=256\nTIMEOUT_SECONDS=12\n",
                encoding="utf-8",
            )
            cfg = OpenRouterConfig.from_env(env)
        self.assertEqual(cfg.api_key, FAKE_KEY)
        self.assertEqual(cfg.model, "meta-llama/llama-3.3-70b-instruct:free")
        self.assertEqual(cfg.max_input_chars, 1234)
        self.assertEqual(cfg.max_output_tokens, 256)
        self.assertEqual(cfg.timeout_seconds, 12.0)

    async def test_model_queue_falls_back_on_429_and_404_in_order(self) -> None:
        models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            models.append(body["model"])
            if len(models) == 1:
                return httpx.Response(429, headers={"retry-after": "1"})
            if len(models) == 2:
                return httpx.Response(404)
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        provider = self._provider(handler)
        result = await provider.generate_with_fallback("test")
        await provider.aclose()
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "ok")
        self.assertEqual(result.model, DEFAULT_FREE_MODELS[2])
        self.assertEqual(models, list(DEFAULT_FREE_MODELS[:3]))

    async def test_model_queue_keeps_earlier_429_retry_after_when_exhausted(self) -> None:
        models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            models.append(json.loads(request.content)["model"])
            if len(models) == 1:
                return httpx.Response(429, headers={"retry-after": "2"})
            return httpx.Response(404)

        provider = self._provider(handler)
        result = await provider.generate_with_fallback("test")
        await provider.aclose()
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.retry_after, 2.0)
        self.assertEqual(models, provider._model_candidates())

    async def test_model_queue_does_not_retry_on_auth_error(self) -> None:
        models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            models.append(json.loads(request.content)["model"])
            return httpx.Response(401, text=f"Invalid key {FAKE_KEY}")

        provider = self._provider(handler)
        result = await provider.generate_with_fallback("test")
        await provider.aclose()
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 401)
        self.assertEqual(models, [DEFAULT_MODEL])

    def test_model_candidates_puts_configured_model_first(self) -> None:
        cfg = OpenRouterConfig(api_key=FAKE_KEY, model=DEFAULT_FREE_MODELS[1])
        provider = OpenRouterProvider(cfg, client=httpx.AsyncClient())
        candidates = provider._model_candidates()
        self.assertEqual(candidates[0], DEFAULT_FREE_MODELS[1])
        self.assertEqual(candidates[1], DEFAULT_MODEL)
        self.assertEqual(len(candidates), len(DEFAULT_FREE_MODELS))

    def test_contract_is_shared_with_groq(self) -> None:
        from providers.base import ProviderResponse as BaseResponse

        self.assertIs(ProviderResponse, BaseResponse)
        resp = ProviderResponse(ok=True, text="ok", provider="openrouter", model=DEFAULT_MODEL)
        self.assertEqual(resp.provider, "openrouter")
        self.assertEqual(resp.model, DEFAULT_MODEL)
        self.assertNotIn(FAKE_KEY, REDACTED)


if __name__ == "__main__":
    unittest.main()
