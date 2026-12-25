"""Bitácora estructurada en JSONL (`robotin/bitacora.jsonl`) y utilidades de trazas."""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from robotin.config import DEFAULT_BITACORA_PATH

_SENSITIVE_KEY_TOKENS = (
    "token",
    "authorization",
    "password",
    "contrasena",
    "contraseña",
    "secret",
    "api_key",
    "apikey",
)

_MAX_RESULT_CHARS = 4000


def _is_sensitive_key(key: str) -> bool:
    lower = key.lower()
    return any(tok in lower for tok in _SENSITIVE_KEY_TOKENS)


def sanitize_for_log(value: Any) -> Any:
    """Elimina o redacta recursivamente credenciales, tokens JWT y contraseñas."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_for_log(v)
        return sanitized
    if isinstance(value, list):
        return [sanitize_for_log(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_for_log(item) for item in value]
    if isinstance(value, str):
        # Evita fugas accidentales de headers Bearer <jwt>
        if value.lower().startswith("bearer "):
            return "Bearer [REDACTED]"
        return value
    return value


def truncate_text(text: str, max_chars: int = _MAX_RESULT_CHARS) -> str:
    """Trunca salidas extensas para mantener la bitácora legible."""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"... [+{len(text) - max_chars} chars]"


@dataclass
class TraceEntry:
    """Registro de una interacción o invocación de herramienta en Robotín."""

    usuario: str
    rol: str
    mensaje: str
    tarjeta: str
    tool: str
    argumentos: dict[str, Any] = field(default_factory=dict)
    resultado: str = ""
    latencia_ms: float = 0.0
    error: str | None = None
    estado: str = "ok"
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    )

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["argumentos"] = sanitize_for_log(self.argumentos)
        raw["resultado"] = truncate_text(str(self.resultado))
        raw["latencia_ms"] = round(float(self.latencia_ms), 2)
        return raw


class BitacoraLogger:
    """Escritor thread-safe de trazas en formato JSON Lines (`robotin/bitacora.jsonl`)."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_BITACORA_PATH
        self._lock = threading.Lock()

    def log(self, entry: TraceEntry) -> dict[str, Any]:
        """Registra una entrada en `bitacora.jsonl` y devuelve el diccionario serializado."""
        record = entry.to_dict()
        line = json.dumps(record, ensure_ascii=False, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return record

    def read_recent(self, limit: int = 50, usuario: str | None = None) -> list[dict[str, Any]]:
        """Lee los registros más recientes de la bitácora (opcionalmente filtrados por usuario)."""
        if not self.path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        with self._lock:
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if usuario is not None and item.get("usuario") != usuario:
                        continue
                    entries.append(item)
        if limit > 0:
            return entries[-limit:]
        return entries
