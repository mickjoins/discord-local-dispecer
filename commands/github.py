"""Comandă `!github` (#111): rulează agy pe pi4 pentru operațiuni GitHub."""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import Callable, Awaitable

from commands.registry import Command, CommandRegistry


def register(registry: CommandRegistry, *, logger: logging.Logger) -> None:
    async def handler(content: str) -> str:
        prompt = content[len("!github"):].strip() if content.lower().startswith("!github") else content.strip()
        if not prompt:
            return "⚠️ Folosire: `!github <prompt>`"
        agy = shutil.which("agy")
        if not agy:
            return "⚠️ agy nu este instalat pe pi4."
        try:
            proc = await asyncio.create_subprocess_exec(
                agy, "-p", prompt + " Execute directly without asking for confirmation.", "--dangerously-skip-permissions", "--mode", "auto",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).resolve().parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            return "⚠️ Timeout la rularea agy."
        out = (stdout or b"").decode("utf-8", "replace").strip()
        err = (stderr or b"").decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            logger.error("agy exit %s: %s", proc.returncode, err)
            return f"⚠️ agy a eșuat (code {proc.returncode})."
        return out or "(fără output)"

    registry.register(Command(name="github", handler=handler, description="Rulează agy pentru operațiuni GitHub."))
