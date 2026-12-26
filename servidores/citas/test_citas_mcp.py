import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import jwt
import pytest
from starlette.testclient import TestClient

os.environ["USE_MOCK_CALENDAR"] = "true"
os.environ["JWT_SECRET"] = "test_secret_123"

import server
from auth import current_user_ctx
from calendar_client import MockCalendarClient

TZ = ZoneInfo("America/Guatemala")


def make_token(rol: str, cliente_id=None, sucursal_id=None, secret="test_secret_123"):
    payload = {
        "sub": f"user_{rol}",
        "rol": rol,
        "cliente_id": cliente_id,
        "sucursal_id": sucursal_id,
        "exp": datetime.now(TZ) + timedelta(minutes=15),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def test_rechaza_401_sin_token_y_token_invalido():
    client = TestClient(server.app)
    r1 = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r1.status_code == 401

    bad_token = make_token("cliente", cliente_id=15, secret="otro_secreto")
    r2 = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {bad_token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r2.status_code == 401


def test_rollback_si_google_calendar_falla():
    mock_fail = MockCalendarClient(fail_on_create=True)
    server.set_calendar_client(mock_fail)

    # Próximo lunes a las 10:00 AM
    hoy = datetime.now(TZ)
    dias_hasta_lunes = (7 - hoy.weekday()) % 7 or 7
    lunes = (hoy + timedelta(days=dias_hasta_lunes)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )

    tok = current_user_ctx.set({"rol": "cliente", "cliente_id": 99})
    try:
        with pytest.raises(RuntimeError, match="Error simulado"):
            server.agendar_cita("Vacunación", "1", lunes.isoformat(), cliente_id=15)

        # Verificar que NO quedó la cita a medias en PostgreSQL
        citas = server.mis_citas()
        assert all(c["inicio"] != lunes.isoformat() for c in citas)
    finally:
        current_user_ctx.reset(tok)


def test_cliente_ignora_cliente_id_ajeno_y_no_cancela_cita_ajena():
    mock_ok = MockCalendarClient(fail_on_create=False)
    server.set_calendar_client(mock_ok)

    hoy = datetime.now(TZ)
    dias_hasta_lunes = (7 - hoy.weekday()) % 7 or 7
    lunes = (hoy + timedelta(days=dias_hasta_lunes)).replace(
        hour=11, minute=0, second=0, microsecond=0
    )

    # Cliente 15 agenda (aunque intenten pasar cliente_id=20, se guarda como 15)
    t15 = current_user_ctx.set({"rol": "cliente", "cliente_id": 15})
    try:
        res = server.agendar_cita("Vacunación", "1", lunes.isoformat(), cliente_id=20)
        assert res["cliente_id"] == 15
        cita_id = res["cita_id"]
    finally:
        current_user_ctx.reset(t15)

    # Cliente 20 intenta cancelar la cita del cliente 15 -> debe fallar por RLS
    t20 = current_user_ctx.set({"rol": "cliente", "cliente_id": 20})
    try:
        with pytest.raises(PermissionError):
            server.cancelar_cita(cita_id)
    finally:
        current_user_ctx.reset(t20)

    # Limpieza: Cliente 15 cancela su propia cita
    t15_clean = current_user_ctx.set({"rol": "cliente", "cliente_id": 15})
    try:
        cancel = server.cancelar_cita(cita_id)
        assert cancel["estado"] == "cancelada"
    finally:
        current_user_ctx.reset(t15_clean)
