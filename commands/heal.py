"""Comanda !heal (issue #219): analizează ultimele 50 de mesaje și deschide issue-uri bug confirmate în cod."""

from __future__ import annotations

import contextvars
import json
import re
from pathlib import Path
from typing import Any

from commands.registry import Command, CommandRegistry
from security.redaction import SecretRegistry

ROOT_DIR = Path(__file__).resolve().parent.parent
# Sursa unică a contextvar-ului: evită importul circular `discord_agent` (teste / spec loader, #225).
HEAL_CHANNEL: contextvars.ContextVar[Any] = contextvars.ContextVar("heal_channel", default=None)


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

    # Cooldownul e aplicat central de AgentHandler.dispatch_command (#138); Command nu are câmp cooldown.
    registry.register(Command(name="heal", handler=handler, description="Analiză bug-uri din ultimele 50 de mesaje"))
