"""Teste pentru ordinea de fallback OpenRouter → Groq (#63). Fără rețea/secrete reale."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from providers import fallback
from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from security.resource_guards import RATE_LIMIT_MESSAGE, TIMEOUT_MESSAGE


class FallbackProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.calls: list[str] = []

    def _patch(self, or_result: ProviderResponse | None = None, groq_result: ProviderResponse | None = None):
        async def or_call(prompt: str, system_prompt: str | None = None) -> ProviderResponse:
            self.calls.append("openrouter")
            if or_result is not None:
                return or_result
            return ProviderResponse(ok=True, text="răspuns OpenRouter", provider="openrouter", model="openrouter/free")

        async def groq_call(prompt: str, system_prompt: str | None = None) -> ProviderResponse:
            self.calls.append("groq")
            if groq_result is not None:
                return groq_result
            return ProviderResponse(ok=True, text="răspuns Groq", provider="groq", model="openai/gpt-oss-120b")

        return (
            patch("providers.fallback.openrouter.generate", or_call),
            patch("providers.fallback.groq.generate", groq_call),
        )

    async def test_provider_order_is_openrouter_then_groq(self) -> None:
        self.assertEqual(fallback.PROVIDER_ORDER, ("openrouter", "groq"))
        or_patch, groq_patch = self._patch()
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertEqual(self.calls, ["openrouter"])
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "openrouter")
        self.assertEqual(result.model, "openrouter/free")

    async def test_fallback_on_429(self) -> None:
        or_fail = ProviderResponse(
            ok=False, error=RATE_LIMIT_MESSAGE, status_code=429, retry_after=3.0, provider="openrouter"
        )
        or_patch, groq_patch = self._patch(or_result=or_fail)
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertEqual(self.calls, ["openrouter", "groq"])
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "groq")

    async def test_fallback_on_unavailable_busy_timeout_and_auth_errors(self) -> None:
        for status in (401, 403, 408, 500, 503):
            with self.subTest(status=status):
                self.calls.clear()
                or_fail = ProviderResponse(ok=False, error="eroare", status_code=status, provider="openrouter")
                or_patch, groq_patch = self._patch(or_result=or_fail)
                with or_patch, groq_patch:
                    result = await fallback.generate("salut")
                self.assertEqual(self.calls, ["openrouter", "groq"])
                self.assertTrue(result.ok)
                self.assertEqual(result.provider, "groq")

        for error in (TIMEOUT_MESSAGE, "⚠️ Eroare temporară."):
            with self.subTest(error=error):
                self.calls.clear()
                or_fail = ProviderResponse(ok=False, error=error, provider="openrouter")
                or_patch, groq_patch = self._patch(or_result=or_fail)
                with or_patch, groq_patch:
                    result = await fallback.generate("salut")
                self.assertEqual(self.calls, ["openrouter", "groq"])
                self.assertTrue(result.ok)

    async def test_unconfigured_openrouter_is_skipped_silently(self) -> None:
        or_fail = ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE, provider="openrouter")
        or_patch, groq_patch = self._patch(or_result=or_fail)
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertEqual(self.calls, ["openrouter", "groq"])
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "groq")

    async def test_groq_failure_returns_last_error(self) -> None:
        or_fail = ProviderResponse(ok=False, error=RATE_LIMIT_MESSAGE, status_code=429, provider="openrouter")
        groq_fail = ProviderResponse(ok=False, error="⚠️ Eroare temporară.", status_code=503, provider="groq")
        or_patch, groq_patch = self._patch(or_result=or_fail, groq_result=groq_fail)
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertEqual(self.calls, ["openrouter", "groq"])
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.provider, "groq")

    async def test_groq_failure_keeps_earlier_429_retry_after(self) -> None:
        or_fail = ProviderResponse(
            ok=False, error=RATE_LIMIT_MESSAGE, status_code=429, retry_after=5.0, provider="openrouter"
        )
        groq_fail = ProviderResponse(
            ok=False, error="⚠️ Eroare temporară.", status_code=503, provider="groq"
        )
        or_patch, groq_patch = self._patch(or_result=or_fail, groq_result=groq_fail)
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.retry_after, 5.0)

    async def test_all_providers_unconfigured_returns_not_configured(self) -> None:
        not_cfg = ProviderResponse(ok=False, error=PROVIDER_NOT_CONFIGURED_MESSAGE)
        or_patch, groq_patch = self._patch(or_result=not_cfg, groq_result=not_cfg)
        with or_patch, groq_patch:
            result = await fallback.generate("salut")
        self.assertEqual(self.calls, ["openrouter", "groq"])
        self.assertFalse(result.ok)
        self.assertEqual(result.error, PROVIDER_NOT_CONFIGURED_MESSAGE)

    async def test_global_budget_cuts_long_fallback_chain(self) -> None:
        import asyncio

        async def slow_call(prompt: str, system_prompt: str | None = None) -> ProviderResponse:
            await asyncio.sleep(0.3)
            return ProviderResponse(ok=False, error="eroare", status_code=503, provider="openrouter")

        with patch("providers.fallback.openrouter.generate", slow_call), patch(
            "providers.fallback.groq.generate", slow_call
        ):
            result = await fallback.generate("salut", budget_seconds=0.05)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, TIMEOUT_MESSAGE)
        self.assertEqual(result.status_code, 408)

    async def test_close_clients_closes_both_providers(self) -> None:
        with patch("providers.fallback.openrouter.close_client") as or_close, patch(
            "providers.fallback.groq.close_client"
        ) as groq_close:
            await fallback.close_clients()
        or_close.assert_awaited_once()
        groq_close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
