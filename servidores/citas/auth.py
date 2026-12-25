from __future__ import annotations

import contextvars
import os
from typing import Any

import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

current_user_ctx: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "current_user_ctx", default={}
)


def get_current_user() -> dict[str, Any]:
    user = current_user_ctx.get()
    if not user or "rol" not in user:
        raise PermissionError("Sesión no autenticada")
    return user


def require_roles(*roles: str) -> dict[str, Any]:
    user = get_current_user()
    if user["rol"] not in roles:
        raise PermissionError(f"Rol '{user['rol']}' no autorizado para esta operación")
    return user


class JWTAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # 1. Validación de Origin (si viene presente)
        origin = request.headers.get("origin")
        allowed = [
            o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()
        ]
        if origin and allowed and origin not in allowed:
            return JSONResponse({"error": "Origin no permitido"}, status_code=403)

        # 2. Validación de Authorization: Bearer <token>
        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse({"error": "Token JWT requerido"}, status_code=401)

        token = auth_header.removeprefix("Bearer ").strip()
        secret = os.getenv("JWT_SECRET", "cambia_este_secreto_compartido_en_equipo")
        try:
            payload = jwt.decode(token, secret, algorithms=["HS256"])
        except jwt.PyJWTError as exc:
            return JSONResponse({"error": f"Token inválido: {exc}"}, status_code=401)

        if payload.get("rol") not in {"cliente", "farmaceutico", "gerente"}:
            return JSONResponse({"error": "Rol inválido en token"}, status_code=401)

        token_ctx = current_user_ctx.set(payload)
        try:
            return await call_next(request)
        finally:
            current_user_ctx.reset(token_ctx)
