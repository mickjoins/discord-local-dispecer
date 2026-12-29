"""Teste pentru validatorul de configurare și gărzi de resurse (#3)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from providers.groq import DEFAULT_MODEL
from providers.openrouter import DEFAULT_MODEL as OPENROUTER_DEFAULT_MODEL

ROOT_DIR = Path(__file__).resolve().parent.parent
CHECK_CONFIG = ROOT_DIR / "tests" / "check_config.py"
INSTALL_SH = ROOT_DIR / "install.sh"
MAIN_EXAMPLE = ROOT_DIR / ".env.example"
GROQ_EXAMPLE = ROOT_DIR / "providers" / "groq.env.example"
OPENROUTER_EXAMPLE = ROOT_DIR / "providers" / "openrouter.env.example"


def _load_check_config():
    spec = importlib.util.spec_from_file_location("check_config_under_test", CHECK_CONFIG)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CheckConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = _load_check_config()

    def _write_valid(
        self,
        tmp: Path,
        *,
        cooldown: str = "2",
        max_chars: str = "8000",
        timeout: str = "25",
        max_output: str = "4096",
    ) -> tuple[Path, Path, Path, Path]:
        main_env = tmp / ".env"
        groq_env = tmp / "providers" / "groq.env"
        or_env = tmp / "providers" / "openrouter.env"
        role = tmp / "rol_agent.info"
        groq_env.parent.mkdir(parents=True, exist_ok=True)
        main_env.write_text(
            f"DISCORD_TOKEN=dummy\nDISCORD_CHANNEL_ID=123\nDISCORD_USER_ID=456\nCOOLDOWN_SECONDS={cooldown}\n",
            encoding="utf-8",
        )
        groq_env.write_text(
            f"GROQ_API_KEY=gsk_FAKEKEY123456789012345678901234567890\n"
            f"MAX_INPUT_CHARS={max_chars}\nMAX_OUTPUT_TOKENS={max_output}\nTIMEOUT_SECONDS={timeout}\n",
            encoding="utf-8",
        )
        role.write_text("rol\n", encoding="utf-8")
        return main_env, groq_env, role, or_env

    def test_valid_config_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp))
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])

    def test_missing_resource_limits_use_safe_defaults_with_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), cooldown="", max_chars="", timeout="")
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertEqual(len(warnings), 3)
            joined = "\n".join(warnings)
            self.assertIn("COOLDOWN_SECONDS", joined)
            self.assertIn("MAX_INPUT_CHARS", joined)
            self.assertIn("TIMEOUT_SECONDS", joined)
            self.assertIn("`2`", joined)
            self.assertIn("`8000`", joined)
            self.assertIn("`25`", joined)

    def test_invalid_resource_limits_are_rejected_without_echoing_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(
                Path(tmp), cooldown="abc", max_chars="-5", timeout="nan", max_output="nu-sunt-număr"
            )
            ok, errors, _ = self.module.run_config_checks(*paths)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 4)
            for err in errors:
                self.assertNotIn("abc", err)
                self.assertNotIn("-5", err)
                self.assertNotIn("nan", err)
                self.assertNotIn("nu-sunt-număr", err)

    def test_max_output_tokens_is_validated_and_warns_when_too_large(self) -> None:
        # #139: MAX_OUTPUT_TOKENS are aceeași sursă unică de adevăr ca runtime-ul.
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), max_output="0")
            ok, errors, _ = self.module.run_config_checks(*paths)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 1)
            self.assertIn("MAX_OUTPUT_TOKENS", errors[0])

            paths = self._write_valid(Path(tmp), max_output="100000")
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertTrue(any("MAX_OUTPUT_TOKENS" in w for w in warnings))

    def test_large_max_input_chars_warns_about_free_model_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), max_chars="24000")
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertTrue(any("MAX_INPUT_CHARS" in w and "8000" in w for w in warnings))

    def test_only_one_configured_provider_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_env, groq_env, role, or_env = self._write_valid(Path(tmp))
            groq_env.write_text("GROQ_API_KEY=\n", encoding="utf-8")
            or_env.write_text('OPENROUTER_API_KEY="sk-or-v1-FAKEKEY123456789012345678901234"\n', encoding="utf-8")
            ok, errors, _ = self.module.run_config_checks(main_env, groq_env, role, or_env)
            self.assertTrue(ok)
            self.assertEqual(errors, [])

            # v0.0.2 upgrade: doar Groq configurat, fără fișier OpenRouter.
            or_env.unlink()
            groq_env.write_text("GROQ_API_KEY=gsk_FAKEKEY123456789012345678901234567890\n", encoding="utf-8")
            ok, errors, _ = self.module.run_config_checks(main_env, groq_env, role, or_env)
            self.assertTrue(ok)
            self.assertEqual(errors, [])

            # Niciun provider configurat → eroare clară, fără secrete.
            groq_env.write_text("GROQ_API_KEY=\n", encoding="utf-8")
            ok, errors, _ = self.module.run_config_checks(main_env, groq_env, role, or_env)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 1)
            self.assertIn("cel puțin un provider", errors[0])

    def test_openrouter_env_limits_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_env, groq_env, role, or_env = self._write_valid(Path(tmp))
            or_env.write_text(
                'OPENROUTER_API_KEY="sk-or-v1-FAKEKEY123456789012345678901234"\n'
                "MAX_INPUT_CHARS=-10\nMAX_OUTPUT_TOKENS=abc\nTIMEOUT_SECONDS=nan\n",
                encoding="utf-8",
            )
            ok, errors, _ = self.module.run_config_checks(main_env, groq_env, role, or_env)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 3)
            self.assertTrue(all("providers/openrouter.env" in e for e in errors))

    def test_task_providers_warns_on_unknown_without_leaking_value(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp))
            paths[0].write_text(
                paths[0].read_text(encoding="utf-8") + "TASK_PROVIDERS=opencode,agentFantoma\n",
                encoding="utf-8",
            )
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertTrue(any("TASK_PROVIDERS" in w for w in warnings))
            self.assertFalse(any("agentFantoma" in w for w in warnings))

    def test_example_files_and_installer_are_in_sync(self) -> None:
        main_example = MAIN_EXAMPLE.read_text(encoding="utf-8")
        groq_example = GROQ_EXAMPLE.read_text(encoding="utf-8")
        or_example = OPENROUTER_EXAMPLE.read_text(encoding="utf-8")
        installer = INSTALL_SH.read_text(encoding="utf-8")

        self.assertIn("COOLDOWN_SECONDS=2", main_example)
        self.assertIn("MAX_INPUT_CHARS=8000", groq_example)
        self.assertIn("MAX_OUTPUT_TOKENS=4096", groq_example)
        self.assertIn("TIMEOUT_SECONDS=25", groq_example)
        self.assertIn("DISCORD_TOKEN=\"\"", main_example)
        self.assertIn("GROQ_API_KEY=\"\"", groq_example)
        self.assertIn(f"GROQ_MODEL=\"{DEFAULT_MODEL}\"", groq_example)
        self.assertIn('OPENROUTER_API_KEY=""', or_example)
        self.assertIn(f'OPENROUTER_MODEL="{OPENROUTER_DEFAULT_MODEL}"', or_example)
        self.assertIn("MAX_INPUT_CHARS=8000", or_example)
        self.assertIn("MAX_OUTPUT_TOKENS=4096", or_example)
        self.assertIn("TIMEOUT_SECONDS=25", or_example)
        # Sursa de adevăr e în repo; installer-ul nu le suprascrie dacă există.
        self.assertIn('if [ ! -f "$PROJECT_DIR/.env.example" ]; then', installer)
        self.assertIn('if [ ! -f "$PROJECT_DIR/providers/groq.env.example" ]; then', installer)
        self.assertIn('if [ ! -f "$PROJECT_DIR/providers/openrouter.env.example" ]; then', installer)
        # Validatorul vine doar din repo; installer-ul nu mai generează/embed-uiește check_config.py.
        self.assertNotIn('cat << \'INNER\' > "$PROJECT_DIR/tests/check_config.py"', installer)


if __name__ == "__main__":
    unittest.main()
