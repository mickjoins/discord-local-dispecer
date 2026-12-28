"""Teste pentru comenzile agentului (#5, #37): !help, !check, registry. Fără rețea."""

from __future__ import annotations

import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import commands.check as check_module
from commands.check import register as register_check
from commands.dispatch import DISCORD_MAX_CHARS, split_for_discord
from commands.help import register as register_help
from commands.registry import Command, CommandRegistry
from providers.groq import ProviderResponse
from security.redaction import REDACTED, SecretRegistry
from security.resource_guards import Cooldown

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"
FAKE_TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"


class CommandRegistryTests(unittest.TestCase):
    def test_register_and_get(self) -> None:
        registry = CommandRegistry()

        async def handler(content: str) -> str:
            return "ok"

        registry.register(Command(name="help", handler=handler, description="desc help"))
        self.assertIsNotNone(registry.get("help"))
        self.assertIsNone(registry.get("nonexistent"))

    def test_list_names_and_descriptions(self) -> None:
        registry = CommandRegistry()

        async def h1(content: str) -> str:
            return "a"

        async def h2(content: str) -> str:
            return "b"

        registry.register(Command(name="check", handler=h2, description="health check"))
        registry.register(Command(name="help", handler=h1, description="list commands"))
        self.assertEqual(registry.list_names(), ("check", "help"))
        descs = registry.list_descriptions()
        self.assertIn("!check — health check", descs)
        self.assertIn("!help — list commands", descs)


class HelpCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.role_text = "Ești un asistent tehnic."
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])

    async def test_help_lists_commands_and_role(self) -> None:
        register_help(self.registry, self.role_text, secrets=self.secrets)
        cmd = self.registry.get("help")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!help")
        self.assertIn("!help — listează comenzile și rolul agentului", reply)
        self.assertIn(self.role_text, reply)
        self.assertIn("🤖 **Comenzi active:**", reply)
        self.assertIn("📋 **Rol agent:**", reply)

    async def test_help_redacts_secret_in_role_text(self) -> None:
        role_with_secret = f"Asistent cu cheie {FAKE_KEY}"
        register_help(self.registry, role_with_secret, secrets=self.secrets)
        cmd = self.registry.get("help")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!help")
        self.assertNotIn(FAKE_KEY, reply)
        self.assertIn(REDACTED, reply)


class CheckCommandTests(unittest.IsolatedAsyncioTestCase):
    """!check e testat cu provideri înjetați, fără patch pe modul (#37, #97)."""

    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_check_command")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def _register(self, provider_calls) -> None:
        register_check(
            self.registry,
            provider_calls=provider_calls,
            cooldown=self.cooldown,
            cooldown_seconds=2.0,
            max_input_chars=8000,
            timeout_seconds=25.0,
            secrets=self.secrets,
            logger=self.logger,
        )

    async def test_check_returns_health_text_on_success(self) -> None:
        openrouter_response = ProviderResponse(
            ok=True, text="pong", provider="openrouter", model="openrouter/free"
        )
        groq_response = ProviderResponse(
            ok=True, text="pong", provider="groq", model="openai/gpt-oss-120b"
        )
        prompts: list[str] = []

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return openrouter_response

        async def fake_groq(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return groq_response

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertEqual(prompts, ["ping", "ping"])
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)
        self.assertIn("✅ OpenRouter: OK (", reply)
        self.assertIn("✅ Groq: OK (", reply)
        self.assertIn("openrouter/free", reply)
        self.assertIn("🛡️ Securitate:", reply)
        self.assertIn("• Cooldown: 2.0s", reply)
        self.assertIn("• Input max: 8000 caractere", reply)
        self.assertIn("⏱️ Timeout: 25.0s", reply)
        self.assertIn("💬 Răspuns de test:", reply)
        self.assertIn("pong", reply)
        self.assertIn("📋 Modele configurate:", reply)
        self.assertIn("OpenRouter:", reply)
        self.assertIn("Groq:", reply)

    async def test_check_afiseaza_modele_configurate(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        with tempfile.TemporaryDirectory() as tmp:
            openrouter_env = Path(tmp) / "openrouter.env"
            openrouter_env.write_text("OPENROUTER_API_KEY=sk-or-fake\n", encoding="utf-8")
            groq_env = Path(tmp) / "groq.env"
            groq_env.write_text("GROQ_API_KEY=gsk_fake\n", encoding="utf-8")
            with (
                patch.object(check_module, "OPENROUTER_ENV", openrouter_env),
                patch.object(check_module, "GROQ_ENV", groq_env),
            ):
                reply = await cmd.handler("!check")
        self.assertIn("📋 Modele configurate:", reply)
        self.assertIn("OpenRouter: openrouter/free — configurat", reply)
        self.assertIn("Groq: openai/gpt-oss-120b — configurat", reply)
        self.assertIn("fallback: openai/gpt-oss-120b, openai/gpt-oss-20b, qwen/qwen3.8-27b", reply)

    async def test_check_afiseaza_modele_neconfigurate(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        with tempfile.TemporaryDirectory() as tmp:
            openrouter_env = Path(tmp) / "openrouter.env"
            openrouter_env.write_text("OPENROUTER_API_KEY=\n", encoding="utf-8")
            groq_env = Path(tmp) / "groq.env"
            groq_env.write_text("GROQ_API_KEY=\n", encoding="utf-8")
            with (
                patch.object(check_module, "OPENROUTER_ENV", openrouter_env),
                patch.object(check_module, "GROQ_ENV", groq_env),
            ):
                reply = await cmd.handler("!check")
        self.assertIn("OpenRouter: openrouter/free — neconfigurat", reply)
        self.assertIn("Groq: openai/gpt-oss-120b — neconfigurat", reply)

    async def test_check_reports_one_provider_failed(self) -> None:
        openrouter_response = ProviderResponse(
            ok=True, text="pong", provider="openrouter", model="openrouter/free"
        )

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return openrouter_response

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(
                ok=False, error="timeout", provider="groq", model="openai/gpt-oss-120b"
            )

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)
        self.assertIn("✅ OpenRouter: OK (", reply)
        self.assertIn("❌ Groq: eșec (", reply)

    async def test_check_reports_all_providers_failed(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="down", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="down", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec (", reply)
        self.assertIn("❌ Groq: eșec (", reply)
        self.assertIn("💬 Răspuns de test:", reply)

    async def test_check_cooldown_blocks_second_call(self) -> None:
        calls = 0

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="pong")

        async def fake_groq(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        first = await cmd.handler("!check")
        second = await cmd.handler("!check")
        self.assertNotEqual(first, "")
        self.assertEqual(second, "")
        self.assertEqual(calls, 2)

    async def test_check_redacts_secret_in_response(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text=f"pong cu cheie {FAKE_KEY}")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertNotIn(FAKE_KEY, reply)
        self.assertIn(REDACTED, reply)

    async def test_check_provider_exception_returns_report(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            raise RuntimeError(f"eroare cu cheie {FAKE_KEY}")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec (", reply)
        self.assertIn("✅ Groq: OK (", reply)
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())

    async def test_check_long_reply_is_paginated_as_whole(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="x" * 5000)

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="y" * 5000)

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertEqual(len(split_for_discord(reply)), 3)
        for chunk in split_for_discord(reply):
            self.assertLessEqual(len(chunk), DISCORD_MAX_CHARS)
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)


if __name__ == "__main__":
    unittest.main()
