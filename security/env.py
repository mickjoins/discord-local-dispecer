"""Cititor .env minimal, doar cu librărie standard (nu loghează valori)."""

from __future__ import annotations

from pathlib import Path


def _strip_inline_comment(value: str) -> str:
    """Taie comentariul ``#`` doar în afara ghilimelelor."""
    quote = ""
    escaped = False
    for idx, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if quote and quote == '"' and char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "#":
            return value[:idx].rstrip()
    return value


def read_env_values(path: Path | str) -> dict[str, str]:
    """Returnează perechile CHEIE -> VALOARE dintr-un fișier .env simplu.

    Suportă ``CHEIE=valoare``, valori între ghilimele, prefix ``export ``
    și comentarii ``#`` (inclusiv inline, după valoarea între ghilimele).
    Valorile nu sunt niciodată logate.
    """
    values: dict[str, str] = {}
    env_file = Path(path)
    if not env_file.is_file():
        return values

    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = _strip_inline_comment(value.strip())
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace('\\"', '"')
        if key:
            values[key] = value
    return values
