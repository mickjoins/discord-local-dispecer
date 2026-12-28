"""Teste pentru !update-llms (#105): fără rețea, fără secrete reale."""

from __future__ import annotations

import io
import logging
import tempfile
import unittest
from pathlib import Path

import httpx

from commands.registry import CommandRegistry
from commands.update_llms import (
    GROQ_MODELS_URL,
    OPENROUTER_MODELS_URL,
    register,
    update_llms,
    update_model_in_env,
)
from providers.groq import DEFAULT_FALLBACK_MODELS
from providers.openrouter import DEFAULT_FREE_MODELS
from security.redaction import SecretRegistry
from security.resource_guards import Cooldown

GROQ_KEY = "gsk_FAKEKEY123456789012345678901234567890"
OR_KEY = "sk-or-v1-FAKEKEY123456789012345678901234"


def _mock_client(models_by_url: dict[str, list[str]], *, status: int = 200) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"data": [{"id": m} for m in models_by_url.get(str(request.url), [])]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class UpdateLlmsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.groq_env = Path(self.tmp.name) / "groq.env"
        self.openrouter_env = Path(self.tmp.name) / "openrouter.env"
        self.groq_env.write_text(
            f"GROQ_API_KEY={GROQ_KEY}\nGROQ_MODEL=openai/gpt-oss-120b\nMAX_INPUT_CHARS=8000\n",
            encoding="utf-8",
        )
        self.openrouter_env.write_text(
            f"OPENROUTER_API_KEY={OR_KEY}\nOPENROUTER_MODEL=openrouter/free\nMAX_INPUT_CHARS=8000\n",
            encoding="utf-8",
        )
        self.secrets = SecretRegistry([GROQ_KEY, OR_KEY])
        logging.getLogger("httpx").setLevel(logging.WARNING)
        self.logger = logging.getLogger("test_update_llms")
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(io.StringIO()))
        self.logger.propagate = False

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_valid_models_leave_config_untouched(self) -> None:
        client = _mock_client(
            {
                OPENROUTER_MODELS_URL: ["openrouter/free", "alt:free"],
                GROQ_MODELS_URL: ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
            }
        )
        before = (self.groq_env.read_text(), self.openrouter_env.read_text())
        result = await update_llms(
            groq_env=self.groq_env, openrouter_env=self.openrouter_env, client=client
        )
        await client.aclose()
        self.assertTrue(result.ok)
        self.assertIn("OpenRouter: openrouter/free — valid", result.text)
        self.assertIn("Groq: openai/gpt-oss-120b — valid", result.text)
        self.assertEqual((self.groq_env.read_text(), self.openrouter_env.read_text()), before)

    async def test_deprecated_models_are_replaced_and_keys_preserved(self) -> None:
        client = _mock_client(
            {
                OPENROUTER_MODELS_URL: list(DEFAULT_FREE_MODELS[1:]),
                GROQ_MODELS_URL: list(DEFAULT_FALLBACK_MODELS[1:]),
            }
        )
        result = await update_llms(
            groq_env=self.groq_env, openrouter_env=self.openrouter_env, client=client
        )
        await client.aclose()
        self.assertTrue(result.ok)
        self.assertIn(f"OpenRouter: openrouter/free → {DEFAULT_FREE_MODELS[1]} (actualizat)", result.text)
        self.assertIn(f"Groq: openai/gpt-oss-120b → {DEFAULT_FALLBACK_MODELS[1]} (actualizat)", result.text)
        self.assertIn(f"GROQ_API_KEY={GROQ_KEY}", self.groq_env.read_text())
        self.assertIn(f"OPENROUTER_API_KEY={OR_KEY}", self.openrouter_env.read_text())
        self.assertIn("MAX_INPUT_CHARS=8000", self.groq_env.read_text())
        self.assertNotIn(GROQ_KEY, result.text or "")
        self.assertNotIn(OR_KEY, result.text or "")

    async def test_catalog_errors_leave_config_untouched(self) -> None:
        client = _mock_client({}, status=503)
        before = (self.groq_env.read_text(), self.openrouter_env.read_text())
        result = await update_llms(
            groq_env=self.groq_env, openrouter_env=self.openrouter_env, client=client
        )
        await client.aclose()
        self.assertTrue(result.ok)
        self.assertIn("catalog indisponibil", result.text)
        self.assertEqual((self.groq_env.read_text(), self.openrouter_env.read_text()), before)

    async def test_unconfigured_providers_are_skipped(self) -> None:
        self.groq_env.write_text("GROQ_API_KEY=\nGROQ_MODEL=openai/gpt-oss-120b\n", encoding="utf-8")
        self.openrouter_env.write_text("OPENROUTER_API_KEY=\nOPENROUTER_MODEL=openrouter/free\n", encoding="utf-8")
        result = await update_llms(
            groq_env=self.groq_env, openrouter_env=self.openrouter_env, client=_mock_client({})
        )
        self.assertIn("neconfigurat", result.text or "")

    def test_update_model_in_env_rejects_injection(self) -> None:
        before = self.groq_env.read_text()
        ok = update_model_in_env(
            self.groq_env, "GROQ_MODEL", "valid-model\nGROQ_API_KEY=overwritten"
        )
        self.assertFalse(ok)
        self.assertEqual(self.groq_env.read_text(), before)

    async def test_handler_applies_cooldown_and_redaction(self) -> None:
        registry = CommandRegistry()
        client = _mock_client(
            {
                OPENROUTER_MODELS_URL: [DEFAULT_FREE_MODELS[1]],
                GROQ_MODELS_URL: [DEFAULT_FALLBACK_MODELS[1]],
            }
        )
        register(
            registry,
            cooldown=Cooldown(30),
            limits=type("L", (), {"max_input_chars": 8000})(),
            secrets=self.secrets,
            logger=self.logger,
            groq_env=self.groq_env,
            openrouter_env=self.openrouter_env,
            client=client,
        )
        cmd = registry.get("update-llms")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!update-llms")
        self.assertIn("actualizat", reply)
        self.assertNotIn(GROQ_KEY, reply)
        self.assertNotIn(OR_KEY, reply)
        self.assertEqual(await cmd.handler("!update-llms"), "")


if __name__ == "__main__":
    unittest.main()
