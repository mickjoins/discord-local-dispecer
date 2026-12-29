"""Contract comun pentru provideri LLM (v0.0.3).

``ProviderResponse`` este sursa de adevăr pentru răspunsul normalizat.
``load_system_prompt`` este partajat (promptul agentului e independent de provider).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("discord_bridge.providers")

ROOT_DIR = Path(__file__).resolve().parent.parent
ROLE_FILE = ROOT_DIR / "rol_agent.info"

DEFAULT_SYSTEM_PROMPT = (
    "Ești un asistent tehnic senior și dispecer de dezvoltare care rulează pe un Raspberry Pi. "
    "Răspunde scurt, clar, la obiect și în limba română."
)

PROVIDER_NOT_CONFIGURED_MESSAGE = (
    "⚠️ Providerul LLM nu este configurat. Rulează ./install.sh într-un terminal real "
    "(fără a partaja cheia în chat/LLM) sau editează local fișierul providerului."
)


@dataclass(frozen=True)
class ProviderResponse:
    """Contract stabil între provideri și dispecer (v1.0 multi-provider)."""

    ok: bool
    text: str = ""
    error: str | None = None
    status_code: int | None = None
    retry_after: float | None = None
    provider: str = ""
    model: str = ""


def max_retry_after(*items: float | ProviderResponse | None) -> float | None:
    """Păstrează cel mai mare `retry_after` dintr-o secvență de încercări (#133)."""
    values: list[float] = []
    for item in items:
        value = item.retry_after if isinstance(item, ProviderResponse) else item
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            values.append(float(value))
    return max(values) if values else None


def load_system_prompt(role_path: Path | str = ROLE_FILE) -> str:
    """System prompt din rol_agent.info, cu fallback sigur dacă e gol/lipsă."""
    try:
        content = Path(role_path).read_text(encoding="utf-8").strip()
    except OSError:
        content = ""
    if not content:
        logger.warning("rol_agent.info gol sau lipsă; se folosește system prompt-ul implicit.")
        return DEFAULT_SYSTEM_PROMPT
    return content
