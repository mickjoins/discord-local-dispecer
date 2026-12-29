"""Comanda !heal (issue #219): analizează ultimele 50 de mesaje și deschide issue-uri bug confirmate în cod."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from commands.registry import Command, CommandRegistry
from discord_agent import HEAL_CHANNEL  # type: ignore
from security.redaction import SecretRegistry

ROOT_DIR = Path(__file__).resolve().parent.parent


def register(registry: CommandRegistry, *, cooldown: Any, limits: Any, secrets: SecretRegistry, logger: Any) -> None:
    async def handler(content: str) -> str:
        channel = HEAL_CHANNEL.get()
        if channel is None:
            return "⚠️ Canal indisponibil."
        try:
            messages = [m async for m in channel.history(limit=50)]
        except Exception as exc:
            return f"⚠️ Nu pot citi istoricul: {exc}"
        return f"Analizate {len(messages)} mesaje. (implementare în curs)"

    registry.register(Command(name="heal", handler=handler, cooldown=cooldown, description="Analiză bug-uri din ultimele 50 de mesaje"))
