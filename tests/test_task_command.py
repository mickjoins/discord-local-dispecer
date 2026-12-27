"""Teste pentru !task + tool-uri GitHub (#107), fără rețea și fără CLI-uri reale."""

from __future__ import annotations

import importlib.util
import io
import logging
import sys
import unittest
from pathlib import Path

from commands.dispatch import split_for_discord
from commands.registry import CommandRegistry
from commands.task import (
    ROOT_DIR,
    TASK_INSTRUCTIONS,
    build_task_prompt,
    find_opencode,
    register as register_task,
    run_opencode,
    task_env,
)
from providers.base import ProviderResponse
from security.redaction import REDACTED, SecretRegistry, friendly_error_message
from security.resource_guards import RATE_LIMIT_MESSAGE, Cooldown, ResourceLimits
from tools.github import (
    commit_push_commands,
    issue_comment_args,
    issue_create_args,
    pr_create_args,
    run_actions,
    run_argv,
)

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"

_SPEC = importlib.util.spec_from_file_location(
    "discord_agent_task", ROOT_DIR / "discord-agent.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_discord_agent = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_discord_agent)


class GitHubToolsTests(unittest.IsolatedAsyncioTestCase):
    def test_builders_use_argv_without_shell(self) -> None:
        self.assertEqual(
            issue_create_args("Titlu", "Corp", repo="peviitor-ro/demo"),
            ("gh", "issue", "create", "--title", "Titlu", "--body", "Corp",
             "--repo", "peviitor-ro/demo"),
        )
        self.assertEqual(
            issue_comment_args(12, "Comentariu"),
            ("gh", "issue", "comment", "12", "--body", "Comentariu"),
        )
        self.assertEqual(
            pr_create_args("PR", "Corp", base="main", head="fix"),
            ("gh", "pr", "create", "--title", "PR", "--body", "Corp",
             "--base", "main", "--head", "fix"),
        )

    def test_commit_push_is_scoped_to_project(self) -> None:
        actions = commit_push_commands("fix: x", ["commands/task.py", "tools/github.py"])
        self.assertEqual(
            actions,
            (
                ("git", "add", "--", "commands/task.py", "tools/github.py"),
                ("git", "commit", "-m", "fix: x"),
                ("git", "push", "origin"),
            ),
        )
        for bad in ("../secret", "/etc/passwd", "a/../../outside"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                commit_push_commands("msg", [bad])
        with self.assertRaises(ValueError):
            commit_push_commands("msg", [])
        with self.assertRaises(ValueError):
            issue_create_args("  ", "corp")
        with self.assertRaises(ValueError):
            issue_comment_args("-1", "corp")
        with self.assertRaises(ValueError):
            pr_create_args("t", "b", base="main; rm -rf /")

    def test_cli_rejects_invalid_input_without_calling_gh(self) -> None:
        import subprocess

        proc = subprocess.run(
            [sys.executable, str(ROOT_DIR / "tools" / "github.py"),
             "issue-create", "--title", "  ", "--body", "corp"],
            cwd=ROOT_DIR, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("title", proc.stdout)

    async def test_run_argv_returns_redacted_output_and_handles_failure(self) -> None:
        secrets = SecretRegistry([FAKE_KEY])
        ok = await run_argv(
            (sys.executable, "-c", f"print('gh OK {FAKE_KEY}')"),
            secrets=secrets,
        )
        self.assertTrue(ok.ok)
        self.assertIn(REDACTED, ok.output)
        self.assertNotIn(FAKE_KEY, ok.output)

        failed = await run_argv(
            (sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(1)"),
        )
        self.assertFalse(failed.ok)
        self.assertIn("boom", failed.output)

        missing = await run_argv(("comanda-inexistenta-xyz",))
        self.assertFalse(missing.ok)
        self.assertEqual(missing.output, friendly_error_message())

        seq = await run_actions(
            (
                (sys.executable, "-c", "print('pas1')"),
                (sys.executable, "-c", "import sys; sys.exit(1)"),
                (sys.executable, "-c", "print('pas3')"),
            )
        )
        self.assertFalse(seq.ok)
        self.assertNotIn("pas3", seq.output)


class TaskCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_task_command")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.limits = ResourceLimits()
        self.secrets = SecretRegistry([FAKE_KEY])
        self.registry = CommandRegistry()

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def _register(self, provider_call) -> None:
        register_task(
            self.registry,
            role_text="Rol de test.",
            provider_call=provider_call,
            cooldown=self.cooldown,
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
        )

    def test_prompt_includes_role_tool_instructions_and_is_truncated(self) -> None:
        prompt = build_task_prompt("x" * 50, "Rol de test.", max_input_chars=20)
        self.assertIn("Rol de test.", prompt)
        self.assertIn(TASK_INSTRUCTIONS, prompt)
        self.assertIn("x" * 20, prompt)
        self.assertNotIn("x" * 21, prompt)
        self.assertIn("tools/github.py", prompt)

    def test_env_keeps_cache_inside_project_for_readonly_home(self) -> None:
        env = task_env()
        self.assertEqual(env["XDG_CACHE_HOME"], str(ROOT_DIR / ".opencode-cache"))
        self.assertEqual(env["XDG_DATA_HOME"], str(ROOT_DIR / ".opencode-data"))
        self.assertIn(str(Path.home() / ".opencode" / "bin"), env["PATH"])

    async def test_task_routes_prompt_and_redacts_output(self) -> None:
        seen: list[str] = []

        async def fake_opencode(prompt: str) -> ProviderResponse:
            seen.append(prompt)
            return ProviderResponse(ok=True, text=f"gata {FAKE_KEY}", provider="opencode")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!task creează un issue")
        self.assertEqual(len(seen), 1)
        self.assertIn("Rol de test.", seen[0])
        self.assertIn("Cerere: creează un issue", seen[0])
        self.assertIn(REDACTED, reply)
        self.assertNotIn(FAKE_KEY, reply)

    async def test_task_empty_returns_usage_without_calling_provider(self) -> None:
        called = False

        async def fake_opencode(prompt: str) -> ProviderResponse:
            nonlocal called
            called = True
            return ProviderResponse(ok=True, text="x")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        reply = await cmd.handler("!task")
        self.assertIn("!task <cerere>", reply)
        self.assertFalse(called)

    async def test_task_cooldown_blocks_second_call(self) -> None:
        calls = 0

        async def fake_opencode(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="ok")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        self.assertNotEqual(await cmd.handler("!task prima"), "")
        self.assertEqual(await cmd.handler("!task a doua"), "")
        self.assertEqual(calls, 1)

    async def test_task_rate_limit_becomes_safe_message_for_future_fallback(self) -> None:
        async def fake_opencode(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="daily limit reached", status_code=429)

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        reply = await cmd.handler("!task ceva")
        self.assertEqual(reply, RATE_LIMIT_MESSAGE)
        for chunk in split_for_discord(reply):
            self.assertLessEqual(len(chunk), 1900)

    async def test_run_opencode_detects_daily_limit_and_redacts_output(self) -> None:
        from unittest.mock import patch

        class FakeProc:
            def __init__(self, out: bytes, code: int) -> None:
                self.out = out
                self.returncode = code

            async def communicate(self):
                return self.out, b""

        import commands.task as task_module

        with patch.object(task_module, "find_opencode", return_value="opencode-stub"):
            with patch.object(
                task_module.asyncio,
                "create_subprocess_exec",
                side_effect=lambda *a, **kw: FakeProc(f"done {FAKE_KEY}".encode(), 0),
            ):
                ok = await run_opencode("prompt", secrets=self.secrets)
                self.assertTrue(ok.ok)
                self.assertIn(REDACTED, ok.text)
                self.assertNotIn(FAKE_KEY, ok.text)
                self.assertEqual(ok.provider, "opencode")

            with patch.object(
                task_module.asyncio,
                "create_subprocess_exec",
                side_effect=lambda *a, **kw: FakeProc(b"Error: daily limit reached", 1),
            ):
                limited = await run_opencode("prompt", secrets=self.secrets)
                self.assertFalse(limited.ok)
                self.assertEqual(limited.status_code, 429)

    async def test_run_opencode_missing_binary_is_non_blocking(self) -> None:
        original = find_opencode
        try:
            import commands.task as task_module

            task_module.find_opencode = lambda: None  # type: ignore[assignment]
            response = await run_opencode("prompt", secrets=self.secrets)
            self.assertFalse(response.ok)
            self.assertEqual(response.error, "opencode nu este instalat")
        finally:
            import commands.task as task_module

            task_module.find_opencode = original  # type: ignore[assignment]

    def test_registry_includes_task_with_help_description(self) -> None:
        registry = _discord_agent.build_command_registry(
            "Rol", self.limits, self.cooldown,
            provider_call=lambda prompt: None,  # type: ignore[arg-type]
        )
        self.assertIn("task", registry.list_names())
        cmd = registry.get("task")
        assert cmd is not None
        self.assertIn("OpenCode", cmd.description)
        self.assertIn("!task —", "\n".join(registry.list_descriptions()))


if __name__ == "__main__":
    unittest.main()
