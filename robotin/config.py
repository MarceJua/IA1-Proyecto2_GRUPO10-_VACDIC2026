"""Configuración y utilidades de Robotín (Capa 1 de seguridad y carga de YAML).

Responsabilidades:
- Cargar variables de entorno desde `.env` (sin sobrescribir variables existentes).
- Leer `robotin/roles.yaml` (matriz de permisos por rol y herramientas que modifican datos).
- Leer `robotin/servers.yaml` expandiendo variables `${VAR:-default}` sin hardcodear IPs.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROBOTIN_DIR = Path(__file__).resolve().parent
REPO_ROOT = ROBOTIN_DIR.parent
DEFAULT_ROLES_PATH = ROBOTIN_DIR / "roles.yaml"
DEFAULT_SERVERS_PATH = ROBOTIN_DIR / "servers.yaml"
DEFAULT_BITACORA_PATH = ROBOTIN_DIR / "bitacora.jsonl"

_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

_ENV_LOADED = False


def load_env(force: bool = False) -> None:
    """Carga `.env` de la raíz del repo y/o `robotin/.env` sin pisar variables del entorno."""
    global _ENV_LOADED
    if _ENV_LOADED and not force:
        return
    for candidate in (REPO_ROOT / ".env", ROBOTIN_DIR / ".env"):
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate, override=False)
    _ENV_LOADED = True


def expand_env_vars(value: str, env: Mapping[str, str] | None = None) -> str:
    """Expande referencias `${VAR}` y `${VAR:-default}` usando POSIX fallback para valores vacíos."""
    source = os.environ if env is None else env

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        default_val = match.group(2)
        raw = source.get(var_name)
        if raw is not None and raw != "":
            return raw
        if default_val is not None:
            return default_val
        return ""

    return _ENV_VAR_PATTERN.sub(_replace, value)


def _expand_recursive(obj: Any, env: Mapping[str, str] | None = None) -> Any:
    if isinstance(obj, str):
        return expand_env_vars(obj, env=env)
    if isinstance(obj, dict):
        return {k: _expand_recursive(v, env=env) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_recursive(item, env=env) for item in obj]
    return obj


def load_roles_config(path: Path | str | None = None) -> dict[str, Any]:
    """Carga y devuelve el contenido de `robotin/roles.yaml`."""
    target = Path(path) if path is not None else DEFAULT_ROLES_PATH
    with target.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Formato inválido en {target}: se esperaba un objeto YAML.")
    return data


def get_allowed_servers(
    rol: str,
    roles_cfg: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Devuelve `{servidor: [tools_permitidas]}` para el rol indicado (vacío si el rol no existe)."""
    cfg = load_roles_config() if roles_cfg is None else roles_cfg
    roles = cfg.get("roles") or {}
    role_entry = roles.get(str(rol).strip().lower())
    if not isinstance(role_entry, dict):
        return {}
    servidores = role_entry.get("servidores") or {}
    allowed: dict[str, list[str]] = {}
    for srv_name, tools in servidores.items():
        if isinstance(tools, list):
            allowed[str(srv_name)] = [str(t) for t in tools]
    return allowed


def get_role_description(
    rol: str,
    roles_cfg: dict[str, Any] | None = None,
) -> str:
    """Devuelve la descripción legible del rol definida en `roles.yaml`."""
    cfg = load_roles_config() if roles_cfg is None else roles_cfg
    roles = cfg.get("roles") or {}
    role_entry = roles.get(str(rol).strip().lower())
    if not isinstance(role_entry, dict):
        return ""
    return str(role_entry.get("descripcion", "")).strip()


def get_mutating_tools(roles_cfg: dict[str, Any] | None = None) -> frozenset[str]:
    """Devuelve el conjunto de tools que modifican datos y requieren confirmación obligatoria."""
    cfg = load_roles_config() if roles_cfg is None else roles_cfg
    raw = cfg.get("herramientas_que_modifican_datos") or []
    return frozenset(str(name).strip() for name in raw if str(name).strip())


def strip_tool_prefix(tool_name: str) -> str:
    """Elimina el prefijo `<tarjeta>__` si la herramienta fue prefijada por colisión."""
    if "__" in tool_name:
        return tool_name.split("__", 1)[1]
    return tool_name


def requires_confirmation(
    tool_name: str,
    roles_cfg: dict[str, Any] | None = None,
    original_tool_name: str | None = None,
) -> bool:
    """Indica si una tool requiere confirmación explícita del usuario antes de ejecutarse."""
    mutating = get_mutating_tools(roles_cfg)
    candidates = {tool_name.strip(), strip_tool_prefix(tool_name.strip())}
    if original_tool_name:
        candidates.add(original_tool_name.strip())
    return any(c in mutating for c in candidates)


def load_servers_config(
    path: Path | str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Carga `robotin/servers.yaml` y expande variables `${VAR:-default}`."""
    load_env()
    target = Path(path) if path is not None else DEFAULT_SERVERS_PATH
    with target.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    servers = raw.get("servers") or {}
    if not isinstance(servers, dict):
        raise ValueError(f"Formato inválido en {target}: falta sección 'servers'.")
    expanded = _expand_recursive(servers, env=env)
    result: dict[str, dict[str, str]] = {}
    for name, info in expanded.items():
        if not isinstance(info, dict):
            continue
        result[str(name)] = {
            "transport": str(info.get("transport", "streamable_http")),
            "url": str(info.get("url", "")).strip(),
            "descripcion": str(info.get("descripcion", "")).strip(),
        }
    return result
