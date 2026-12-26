"""Autenticación de usuarios (bcrypt) y firma/validación JWT (HS256) para Robotín.

Alineado 100% con el contrato global de GEMINI.md y los servidores MCP del equipo:
- Tabla: `farmacia.usuario_app` (consultada con `FARMACIA_DB_URL` / usuario `robotin_auth`).
- Columnas: `usuario_id`, `usuario`, `hash_contrasena`, `rol`, `cliente_id`, `sucursal_id`.
- Payload JWT (HS256):
    {
        "sub": "<usuario>",         # string no vacío (requerido por golang-jwt RegisteredClaims)
        "rol": "cliente | farmaceutico | gerente",
        "cliente_id": int | null,
        "sucursal_id": int | null,
        "iat": int,
        "exp": int
    }
- El modelo de lenguaje NUNCA recibe el token ni puede alterar `rol` ni `cliente_id`.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import bcrypt
import jwt
import psycopg

from robotin.config import load_env

VALID_ROLES = frozenset({"cliente", "farmaceutico", "gerente"})


class AuthenticationError(Exception):
    """Error controlado de inicio de sesión o validación de sesión."""


@dataclass(frozen=True)
class UserSession:
    """Sesión autenticada de Robotín.

    `token` solo se usa para inyectar `Authorization: Bearer <token>` en el cliente MCP
    y jamás debe exponerse en prompts, herramientas ni bitácoras.
    """

    usuario_id: int
    usuario: str
    rol: str
    cliente_id: int | None
    sucursal_id: int | None
    token: str
    exp: int

    def public_context(self) -> dict[str, Any]:
        """Devuelve únicamente metadatos no sensibles de la sesión (sin token)."""
        return {
            "usuario_id": self.usuario_id,
            "usuario": self.usuario,
            "rol": self.rol,
            "cliente_id": self.cliente_id,
            "sucursal_id": self.sucursal_id,
        }

    def is_expired(self, leeway_seconds: int = 30) -> bool:
        return int(time.time()) >= (self.exp - leeway_seconds)


def get_jwt_secret() -> str:
    """Obtiene el secreto compartido `JWT_SECRET` desde las variables de entorno."""
    load_env()
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError(
            "La variable de entorno JWT_SECRET es obligatoria para firmar sesiones de Robotín."
        )
    return secret


def get_jwt_expire_minutes() -> int:
    """Obtiene la duración del JWT en minutos (`JWT_EXPIRE_MINUTES`, por defecto 30)."""
    load_env()
    raw = os.environ.get("JWT_EXPIRE_MINUTES", "30").strip()
    try:
        minutes = int(raw)
    except ValueError as exc:
        raise ValueError(f"JWT_EXPIRE_MINUTES inválido: {raw!r}") from exc
    if minutes <= 0:
        raise ValueError("JWT_EXPIRE_MINUTES debe ser un entero positivo.")
    return minutes


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verifica una contraseña en texto plano contra un hash bcrypt (`$2a$` / `$2b$`)."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except (ValueError, TypeError):
        return False


def create_jwt_token(
    usuario: str,
    rol: str,
    cliente_id: int | None = None,
    sucursal_id: int | None = None,
    *,
    secret: str | None = None,
    expire_minutes: int | None = None,
    now: int | None = None,
) -> tuple[str, int]:
    """Firma un token JWT HS256 compatible con los 5 servidores MCP.

    Devuelve `(token, exp_timestamp)`.
    """
    sub = str(usuario).strip()
    if not sub:
        raise ValueError("El claim 'sub' (usuario) es obligatorio y no puede estar vacío.")

    rol_norm = str(rol).strip().lower()
    if rol_norm not in VALID_ROLES:
        raise ValueError(f"Rol no permitido: {rol!r}. Debe ser uno de {sorted(VALID_ROLES)}.")

    if rol_norm == "cliente" and cliente_id is None:
        raise ValueError("Un usuario con rol 'cliente' debe tener un 'cliente_id' entero.")

    secret_val = secret if secret is not None else get_jwt_secret()
    if not secret_val.strip():
        raise ValueError("El secreto JWT no puede estar vacío.")

    ttl_min = expire_minutes if expire_minutes is not None else get_jwt_expire_minutes()
    if ttl_min <= 0:
        raise ValueError("La expiración del JWT debe ser mayor a 0 minutos.")

    iat = int(time.time()) if now is None else int(now)
    exp = iat + (ttl_min * 60)

    payload: dict[str, Any] = {
        "sub": sub,
        "rol": rol_norm,
        "cliente_id": int(cliente_id) if cliente_id is not None else None,
        "sucursal_id": int(sucursal_id) if sucursal_id is not None else None,
        "iat": iat,
        "exp": exp,
    }
    token = jwt.encode(payload, secret_val, algorithm="HS256")
    return token, exp


def decode_jwt_token(token: str, *, secret: str | None = None) -> dict[str, Any]:
    """Valida y decodifica un token JWT HS256 con los mismos requisitos que los servidores MCP."""
    secret_val = secret if secret is not None else get_jwt_secret()
    claims = jwt.decode(
        token,
        secret_val,
        algorithms=["HS256"],
        options={"require": ["sub", "rol", "exp"]},
    )
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise jwt.InvalidTokenError("Claim 'sub' ausente o inválido.")
    if claims.get("rol") not in VALID_ROLES:
        raise jwt.InvalidTokenError("Claim 'rol' no permitido.")
    return claims


def authenticate_user(
    username: str,
    password: str,
    *,
    db_url: str | None = None,
    secret: str | None = None,
    expire_minutes: int | None = None,
    connection_factory: Callable[[str], Any] | None = None,
) -> UserSession:
    """Autentica un usuario contra `farmacia.usuario_app` (rol `robotin_auth`) y firma su JWT."""
    load_env()
    clean_user = username.strip()
    if not clean_user or not password:
        raise AuthenticationError("Debe ingresar usuario y contraseña.")

    url = (db_url if db_url is not None else os.environ.get("FARMACIA_DB_URL", "")).strip()
    if not url:
        raise AuthenticationError(
            "No está configurada la variable FARMACIA_DB_URL para autenticar usuarios."
        )

    connect = connection_factory or (lambda dsn: psycopg.connect(dsn, connect_timeout=5))

    try:
        with connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT usuario_id, usuario, hash_contrasena, rol, cliente_id, sucursal_id
                    FROM farmacia.usuario_app
                    WHERE usuario = %s
                    """,
                    (clean_user,),
                )
                row = cur.fetchone()
    except AuthenticationError:
        raise
    except Exception as exc:
        raise AuthenticationError(
            f"No fue posible conectar con la base de datos de autenticación: {exc}"
        ) from exc

    if row is None:
        raise AuthenticationError("Usuario o contraseña incorrectos.")

    usuario_id, db_usuario, hash_contrasena, rol, cliente_id, sucursal_id = row
    if not verify_password(password, str(hash_contrasena or "")):
        raise AuthenticationError("Usuario o contraseña incorrectos.")

    rol_norm = str(rol).strip().lower()
    if rol_norm not in VALID_ROLES:
        raise AuthenticationError(f"El usuario tiene un rol no reconocido: {rol!r}.")

    token, exp = create_jwt_token(
        usuario=str(db_usuario),
        rol=rol_norm,
        cliente_id=int(cliente_id) if cliente_id is not None else None,
        sucursal_id=int(sucursal_id) if sucursal_id is not None else None,
        secret=secret,
        expire_minutes=expire_minutes,
    )

    return UserSession(
        usuario_id=int(usuario_id),
        usuario=str(db_usuario),
        rol=rol_norm,
        cliente_id=int(cliente_id) if cliente_id is not None else None,
        sucursal_id=int(sucursal_id) if sucursal_id is not None else None,
        token=token,
        exp=exp,
    )


def refresh_session_token(
    session: UserSession,
    *,
    secret: str | None = None,
    expire_minutes: int | None = None,
) -> UserSession:
    """Renueva el JWT de una sesión ya autenticada conservando rol, cliente_id y sucursal_id."""
    token, exp = create_jwt_token(
        usuario=session.usuario,
        rol=session.rol,
        cliente_id=session.cliente_id,
        sucursal_id=session.sucursal_id,
        secret=secret,
        expire_minutes=expire_minutes,
    )
    return UserSession(
        usuario_id=session.usuario_id,
        usuario=session.usuario,
        rol=session.rol,
        cliente_id=session.cliente_id,
        sucursal_id=session.sucursal_id,
        token=token,
        exp=exp,
    )
