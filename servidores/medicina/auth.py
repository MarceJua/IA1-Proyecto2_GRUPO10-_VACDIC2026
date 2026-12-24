"""Autenticación JWT HS256, validación de Origin y control de roles (Capa 2).

Contrato global (GEMINI.md):
- Encabezado obligatorio: Authorization: Bearer <token>
- Algoritmo: HS256 con secreto compartido JWT_SECRET
- Payload: sub, rol, cliente_id, sucursal_id, exp
- Rechaza con HTTP 401 sin token o con token inválido/expirado.
- Rechaza con HTTP 403 si Origin no es permitido o si el rol no tiene acceso
  a la tarjeta de Medicina (solo farmaceutico y gerente).
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import time
from typing import Any
from urllib.parse import urlparse

import jwt

ROLES_PERMITIDOS = frozenset({"farmaceutico", "gerente"})

current_jwt_claims: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "current_jwt_claims", default=None
)

_TAILSCALE_HOST_RE = re.compile(r"^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}$")


def get_jwt_secret() -> str:
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError("La variable de entorno JWT_SECRET es obligatoria.")
    return secret


def crear_token_servicio(
    rol: str = "farmaceutico",
    sub: str = "servicio-medicina",
    sucursal_id: int = 1,
    ttl_segundos: int = 300,
) -> str:
    """Firma un token JWT HS256 de servicio para consultar al Servidor 4 (Base de Datos)."""
    ahora = int(time.time())
    payload = {
        "sub": sub,
        "rol": rol,
        "cliente_id": None,
        "sucursal_id": sucursal_id,
        "iat": ahora,
        "exp": ahora + ttl_segundos,
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def validar_token(auth_header: str | None) -> tuple[dict[str, Any] | None, str | None]:
    """Valida el encabezado Authorization: Bearer <jwt>. Devuelve (claims, error)."""
    if not auth_header:
        return None, "Falta el encabezado Authorization: Bearer <token>."

    partes = auth_header.split(" ", 1)
    if len(partes) != 2 or partes[0].lower() != "bearer" or not partes[1].strip():
        return None, "Formato de Authorization inválido. Use: Bearer <token>."

    token = partes[1].strip()
    try:
        claims = jwt.decode(
            token,
            get_jwt_secret(),
            algorithms=["HS256"],
            options={"require": ["sub", "rol", "exp"]},
        )
    except jwt.ExpiredSignatureError:
        return None, "Token JWT expirado."
    except jwt.InvalidTokenError:
        return None, "Token JWT inválido o firma incorrecta."

    return claims, None


def origen_permitido(origin: str | None) -> bool:
    """Valida el encabezado Origin según la especificación Streamable HTTP MCP.

    - Sin Origin (clientes CLI/Python/Go sin navegador): permitido.
    - localhost / 127.0.0.1 (MCP Inspector, Robotín local): permitido.
    - IPs de la red privada Tailscale (100.64.0.0/10): permitido.
    - Orígenes explícitos en ALLOWED_ORIGINS (separados por coma): permitido.
    """
    if not origin:
        return True

    extras = [
        o.strip().rstrip("/")
        for o in os.environ.get("ALLOWED_ORIGINS", "").split(",")
        if o.strip()
    ]
    if origin.rstrip("/") in extras:
        return True

    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False

    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    if _TAILSCALE_HOST_RE.match(host):
        return True

    return False


async def _enviar_json(
    send: Any,
    status: int,
    body: dict[str, Any],
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(payload)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


def _cors_headers(origin: str | None) -> list[tuple[bytes, bytes]]:
    if not origin:
        return []
    return [
        (b"access-control-allow-origin", origin.encode("utf-8")),
        (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
        (
            b"access-control-allow-headers",
            b"Authorization, Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID",
        ),
        (b"access-control-expose-headers", b"Mcp-Session-Id"),
        (b"vary", b"Origin"),
    ]


class SecurityMiddleware:
    """Middleware ASGI puro que preserva el lifespan de FastMCP Streamable HTTP."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "").upper()
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        origin = headers.get("origin")

        # 1. Validación estricta de Origin
        if not origen_permitido(origin):
            await _enviar_json(
                send,
                403,
                {"error": "Origin no autorizado.", "codigo": "ORIGIN_FORBIDDEN"},
            )
            return

        cors = _cors_headers(origin)

        # 2. Preflight CORS (requerido por MCP Inspector en navegador)
        if method == "OPTIONS":
            await send({"type": "http.response.start", "status": 204, "headers": cors})
            await send({"type": "http.response.body", "body": b""})
            return

        # 3. Endpoint de salud para Docker healthcheck (sin exponer datos)
        if path == "/health":
            await _enviar_json(
                send,
                200,
                {"status": "ok", "servicio": "medicina", "puerto": 8001},
                extra_headers=cors,
            )
            return

        # 4. Validación JWT obligatoria para /mcp y cualquier otra ruta
        claims, error = validar_token(headers.get("authorization"))
        if error or claims is None:
            await _enviar_json(
                send,
                401,
                {"error": error or "No autorizado.", "codigo": "UNAUTHORIZED"},
                extra_headers=cors + [(b"www-authenticate", b'Bearer realm="medicina-mcp"')],
            )
            return

        # 5. Control de acceso por rol (Medicina: solo farmaceutico y gerente)
        rol = str(claims.get("rol", "")).lower()
        if rol not in ROLES_PERMITIDOS:
            await _enviar_json(
                send,
                403,
                {
                    "error": f"El rol '{rol}' no tiene permiso para acceder al servidor de Medicina.",
                    "codigo": "ROLE_FORBIDDEN",
                },
                extra_headers=cors,
            )
            return

        async def send_con_cors(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start" and cors:
                existing = list(message.get("headers", []))
                existing_keys = {k.lower() for k, _ in existing}
                for ck, cv in cors:
                    if ck.lower() not in existing_keys:
                        existing.append((ck, cv))
                message = {**message, "headers": existing}
            await send(message)

        token_ctx = current_jwt_claims.set(claims)
        try:
            await self.app(scope, receive, send_con_cors)
        finally:
            current_jwt_claims.reset(token_ctx)
