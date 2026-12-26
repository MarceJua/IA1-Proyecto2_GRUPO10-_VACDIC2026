from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
import uvicorn
from auth import JWTAuthMiddleware, require_roles
from calendar_client import CalendarClient, build_calendar_client
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from psycopg import errors

load_dotenv()

TZ = ZoneInfo("America/Guatemala")
CANCELACION_HORAS_MIN = 2
POLITICA_CANCELACION = (
    f"Las citas pueden cancelarse hasta {CANCELACION_HORAS_MIN} horas antes de la hora de inicio. "
    "No se permiten cancelaciones de citas pasadas ni de otros clientes."
)

mcp = FastMCP("Servidor Citas - Robotín")
_calendar_client: CalendarClient | None = None


def get_calendar() -> CalendarClient:
    global _calendar_client
    if _calendar_client is None:
        _calendar_client = build_calendar_client()
    return _calendar_client


def set_calendar_client(client: CalendarClient) -> None:
    global _calendar_client
    _calendar_client = client


@contextmanager
def db_transaction(user: dict[str, Any]):
    """Abre transacción en PostgreSQL fijando SET LOCAL para activar RLS."""
    db_url = os.getenv(
        "CITAS_DB_URL", "postgresql://robotin_citas:citas_dev_pass@localhost:5434/citas"
    )
    with psycopg.connect(db_url) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('app.rol', %s, true);", (str(user["rol"]),))
            if user.get("cliente_id") is not None:
                conn.execute(
                    "SELECT set_config('app.cliente_id', %s, true);",
                    (str(user["cliente_id"]),),
                )
            if user.get("sucursal_id") is not None:
                conn.execute(
                    "SELECT set_config('app.sucursal_id', %s, true);",
                    (str(user["sucursal_id"]),),
                )
            yield conn


def _resolver_sucursal_id(conn: psycopg.Connection, sucursal: str) -> int:
    if str(sucursal).isdigit():
        row = conn.execute(
            "SELECT DISTINCT sucursal_id FROM horario_atencion WHERE sucursal_id = %s;",
            (int(sucursal),),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT DISTINCT sucursal_id FROM horario_atencion WHERE LOWER(sucursal_nombre) LIKE LOWER(%s) LIMIT 1;",
            (f"%{sucursal}%",),
        ).fetchone()
    if not row:
        raise ValueError(f"Sucursal no encontrada: {sucursal}")
    return int(row[0])


def _resolver_servicio(conn: psycopg.Connection, servicio: str) -> tuple[int, str, int]:
    row = conn.execute(
        "SELECT id, nombre, duracion_minutos FROM servicio WHERE LOWER(nombre) = LOWER(%s) LIMIT 1;",
        (servicio.strip(),),
    ).fetchone()
    if not row:
        raise ValueError(f"Servicio no encontrado: {servicio}")
    return int(row[0]), str(row[1]), int(row[2])


def _calcular_disponibilidad(
    conn: psycopg.Connection,
    servicio_id: int,
    duracion_min: int,
    sucursal_id: int,
    fecha_dt: date,
) -> list[str]:
    dow = (
        fecha_dt.weekday() + 1
    ) % 7  # Python: Lun=0..Dom=6 -> Postgres DOW: Dom=0..Sab=6
    horarios = conn.execute(
        """
        SELECT hora_inicio, hora_fin
        FROM horario_atencion
        WHERE servicio_id = %s AND sucursal_id = %s AND dia_semana = %s
        ORDER BY hora_inicio;
        """,
        (servicio_id, sucursal_id, dow),
    ).fetchall()
    if not horarios:
        return []

    dia_ini = datetime.combine(fecha_dt, time.min, tzinfo=TZ)
    dia_fin = datetime.combine(fecha_dt, time.max, tzinfo=TZ)

    # 1. Espacios ocupados en Google Calendar (freebusy)
    ocupados = get_calendar().get_busy_slots(sucursal_id, dia_ini, dia_fin)

    # 2. Espacios ocupados en PostgreSQL (visibles al rol actual)
    filas = conn.execute(
        """
        SELECT inicio, fin FROM cita
        WHERE sucursal_id = %s AND estado = 'confirmada' AND inicio < %s AND fin > %s;
        """,
        (sucursal_id, dia_fin, dia_ini),
    ).fetchall()
    for ini_db, fin_db in filas:
        ocupados.append((ini_db.astimezone(TZ), fin_db.astimezone(TZ)))

    ahora = datetime.now(TZ)
    libres: list[str] = []
    paso = timedelta(minutes=duracion_min)
    for h_ini, h_fin in horarios:
        actual = datetime.combine(fecha_dt, h_ini, tzinfo=TZ)
        limite = datetime.combine(fecha_dt, h_fin, tzinfo=TZ)
        while actual + paso <= limite:
            fin_slot = actual + paso
            if actual > ahora:
                choca = any(
                    actual < o_fin and fin_slot > o_ini for o_ini, o_fin in ocupados
                )
                if not choca:
                    libres.append(actual.isoformat())
            actual = fin_slot
    return libres


# =============================================================================
# 7 TOOLS
# =============================================================================


@mcp.tool()
def listar_servicios() -> list[dict[str, Any]]:
    """Lista los servicios disponibles con duración y sucursales donde se ofrecen."""
    user = require_roles("cliente", "farmaceutico", "gerente")
    with db_transaction(user) as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.nombre, s.duracion_minutos, s.descripcion,
                   ARRAY_AGG(DISTINCT h.sucursal_nombre) AS sucursales
            FROM servicio s
            LEFT JOIN horario_atencion h ON h.servicio_id = s.id
            GROUP BY s.id ORDER BY s.id;
            """
        ).fetchall()
        return [
            {
                "id": r[0],
                "nombre": r[1],
                "duracion_minutos": r[2],
                "descripcion": r[3],
                "sucursales": [s for s in (r[4] or []) if s],
            }
            for r in rows
        ]


@mcp.tool()
def consultar_disponibilidad(
    servicio: str, sucursal: str, fecha: str
) -> dict[str, Any]:
    """Consulta espacios libres del día (YYYY-MM-DD) según horario de atención y Google Calendar."""
    user = require_roles("cliente", "farmaceutico", "gerente")
    fecha_dt = date.fromisoformat(fecha)
    if fecha_dt < datetime.now(TZ).date():
        raise ValueError("No se puede consultar disponibilidad en fechas pasadas.")
    with db_transaction(user) as conn:
        serv_id, serv_nom, duracion = _resolver_servicio(conn, servicio)
        suc_id = _resolver_sucursal_id(conn, sucursal)
        slots = _calcular_disponibilidad(conn, serv_id, duracion, suc_id, fecha_dt)
        return {
            "servicio": serv_nom,
            "sucursal_id": suc_id,
            "fecha": fecha,
            "duracion_minutos": duracion,
            "horarios_disponibles": slots,
        }


@mcp.tool()
def agendar_cita(
    servicio: str,
    sucursal: str,
    inicio: str,
    cliente_id: int | None = None,
) -> dict[str, Any]:
    """Agenda una cita validando horario, BD (EXCLUDE) y Google Calendar en una misma transacción."""
    user = require_roles("cliente", "farmaceutico")
    if user["rol"] == "cliente":
        # Regla crítica: para cliente se ignora cualquier cliente_id recibido y se usa el del token
        target_cliente_id = int(user["cliente_id"])
    else:
        if cliente_id is None:
            raise ValueError("El farmacéutico debe indicar el cliente_id para agendar.")
        target_cliente_id = int(cliente_id)

    inicio_dt = datetime.fromisoformat(inicio)
    if inicio_dt.tzinfo is None:
        inicio_dt = inicio_dt.replace(tzinfo=TZ)
    else:
        inicio_dt = inicio_dt.astimezone(TZ)

    if inicio_dt <= datetime.now(TZ):
        raise ValueError("No se puede agendar una cita en una fecha u hora pasada.")

    with db_transaction(user) as conn:
        serv_id, serv_nom, duracion = _resolver_servicio(conn, servicio)
        suc_id = _resolver_sucursal_id(conn, sucursal)
        if user["rol"] == "farmaceutico" and suc_id != int(user["sucursal_id"]):
            raise PermissionError(
                "Un farmacéutico solo puede agendar citas en su propia sucursal."
            )

        fin_dt = inicio_dt + timedelta(minutes=duracion)
        dow = (inicio_dt.weekday() + 1) % 7
        en_horario = conn.execute(
            """
            SELECT 1 FROM horario_atencion
            WHERE servicio_id = %s AND sucursal_id = %s AND dia_semana = %s
              AND hora_inicio <= %s AND hora_fin >= %s;
            """,
            (serv_id, suc_id, dow, inicio_dt.time(), fin_dt.time()),
        ).fetchone()
        if not en_horario:
            raise ValueError(
                "El horario solicitado está fuera del horario de atención."
            )

        # Verificar disponibilidad en Google Calendar
        ocupados = get_calendar().get_busy_slots(suc_id, inicio_dt, fin_dt)
        if ocupados:
            raise ValueError("El horario ya está ocupado en Google Calendar.")

        try:
            row = conn.execute(
                """
                INSERT INTO cita (cliente_id, servicio_id, sucursal_id, inicio, fin, estado)
                VALUES (%s, %s, %s, %s, %s, 'confirmada')
                RETURNING id;
                """,
                (target_cliente_id, serv_id, suc_id, inicio_dt, fin_dt),
            ).fetchone()
            cita_id = int(row[0])
        except errors.ExclusionViolation as exc:
            raise ValueError(
                "Ya existe una cita confirmada en ese horario y sucursal."
            ) from exc

        # Si Google Calendar falla aquí, la excepción hace ROLLBACK automático en PostgreSQL
        event_id = get_calendar().create_event(
            sucursal_id=suc_id,
            summary=f"{serv_nom} - Cliente #{target_cliente_id}",
            inicio=inicio_dt,
            fin=fin_dt,
            cita_id=cita_id,
        )
        conn.execute(
            "UPDATE cita SET google_event_id = %s WHERE id = %s;", (event_id, cita_id)
        )

        return {
            "cita_id": cita_id,
            "cliente_id": target_cliente_id,
            "servicio": serv_nom,
            "sucursal_id": suc_id,
            "inicio": inicio_dt.isoformat(),
            "fin": fin_dt.isoformat(),
            "google_event_id": event_id,
            "estado": "confirmada",
        }


@mcp.tool()
def mis_citas() -> list[dict[str, Any]]:
    """Devuelve las citas futuras del cliente autenticado (leídas de PostgreSQL con RLS)."""
    user = require_roles("cliente")
    with db_transaction(user) as conn:
        rows = conn.execute(
            """
            SELECT c.id, s.nombre, c.sucursal_id, c.inicio, c.fin, c.estado
            FROM cita c
            JOIN servicio s ON s.id = c.servicio_id
            WHERE c.inicio >= NOW()
            ORDER BY c.inicio;
            """
        ).fetchall()
        return [
            {
                "cita_id": r[0],
                "servicio": r[1],
                "sucursal_id": r[2],
                "inicio": r[3].astimezone(TZ).isoformat(),
                "fin": r[4].astimezone(TZ).isoformat(),
                "estado": r[5],
            }
            for r in rows
        ]


@mcp.tool()
def cancelar_cita(cita_id: int) -> dict[str, Any]:
    """Cancela una cita si pertenece al cliente (o sucursal del farmacéutico) y cumple la política."""
    user = require_roles("cliente", "farmaceutico")
    with db_transaction(user) as conn:
        row = conn.execute(
            "SELECT id, sucursal_id, inicio, estado, google_event_id FROM cita WHERE id = %s;",
            (cita_id,),
        ).fetchone()
        if not row:
            raise PermissionError(
                "Cita no encontrada o no tienes permisos para cancelarla."
            )

        _, suc_id, inicio_dt, estado, event_id = row
        if estado == "cancelada":
            raise ValueError("La cita ya estaba cancelada.")

        ahora = datetime.now(TZ)
        if inicio_dt.astimezone(TZ) - ahora < timedelta(hours=CANCELACION_HORAS_MIN):
            raise ValueError(
                f"Fuera de plazo: solo se puede cancelar con al menos {CANCELACION_HORAS_MIN} horas de anticipación."
            )

        conn.execute("UPDATE cita SET estado = 'cancelada' WHERE id = %s;", (cita_id,))
        if event_id:
            get_calendar().delete_event(int(suc_id), str(event_id))

        return {"cita_id": cita_id, "estado": "cancelada"}


@mcp.tool()
def agenda_sucursal(sucursal: str, fecha: str) -> list[dict[str, Any]]:
    """Lista las citas del día (YYYY-MM-DD) de una sucursal."""
    user = require_roles("farmaceutico", "gerente")
    fecha_dt = date.fromisoformat(fecha)
    dia_ini = datetime.combine(fecha_dt, time.min, tzinfo=TZ)
    dia_fin = datetime.combine(fecha_dt, time.max, tzinfo=TZ)
    with db_transaction(user) as conn:
        suc_id = _resolver_sucursal_id(conn, sucursal)
        if user["rol"] == "farmaceutico" and suc_id != int(user["sucursal_id"]):
            raise PermissionError(
                "Solo puedes consultar la agenda de tu propia sucursal."
            )
        rows = conn.execute(
            """
            SELECT c.id, c.cliente_id, s.nombre, c.inicio, c.fin, c.estado, c.asistio
            FROM cita c
            JOIN servicio s ON s.id = c.servicio_id
            WHERE c.sucursal_id = %s AND c.inicio BETWEEN %s AND %s
            ORDER BY c.inicio;
            """,
            (suc_id, dia_ini, dia_fin),
        ).fetchall()
        return [
            {
                "cita_id": r[0],
                "cliente_id": r[1],
                "servicio": r[2],
                "inicio": r[3].astimezone(TZ).isoformat(),
                "fin": r[4].astimezone(TZ).isoformat(),
                "estado": r[5],
                "asistio": r[6],
            }
            for r in rows
        ]


@mcp.tool()
def registrar_asistencia(cita_id: int, asistio: bool) -> dict[str, Any]:
    """Marca en la BD y en Google Calendar si el cliente asistió a su cita."""
    user = require_roles("farmaceutico")
    with db_transaction(user) as conn:
        row = conn.execute(
            "SELECT sucursal_id, google_event_id FROM cita WHERE id = %s;",
            (cita_id,),
        ).fetchone()
        if not row:
            raise PermissionError("Cita no encontrada en tu sucursal.")
        suc_id, event_id = row
        conn.execute("UPDATE cita SET asistio = %s WHERE id = %s;", (asistio, cita_id))
        if event_id:
            get_calendar().mark_attendance(int(suc_id), str(event_id), asistio)
        return {"cita_id": cita_id, "asistio": asistio}


# =============================================================================
# 3 RESOURCES
# =============================================================================


@mcp.resource("citas://servicios")
def resource_servicios() -> str:
    """Catálogo de servicios, duración, sucursales y horarios de atención."""
    return json.dumps(listar_servicios(), ensure_ascii=False, indent=2)


@mcp.resource("citas://politica-cancelacion")
def resource_politica_cancelacion() -> str:
    """Plazo y condiciones para cancelar o reprogramar citas."""
    require_roles("cliente", "farmaceutico", "gerente")
    return POLITICA_CANCELACION


@mcp.resource("citas://agenda/{sucursal}/{fecha}")
def resource_agenda(sucursal: str, fecha: str) -> str:
    """Agenda de una sucursal en una fecha (YYYY-MM-DD)."""
    return json.dumps(agenda_sucursal(sucursal, fecha), ensure_ascii=False, indent=2)


# =============================================================================
# 2 PROMPTS
# =============================================================================


@mcp.prompt()
def agendar_guiado(servicio: str) -> str:
    """Guía paso a paso para agendar una cita confirmando antes de ejecutar."""
    require_roles("cliente", "farmaceutico")
    return (
        f"El usuario desea agendar una cita para el servicio '{servicio}'. "
        "1) Pide la sucursal y fecha si faltan. "
        "2) Llama a consultar_disponibilidad para proponer horarios libres. "
        "3) Pide confirmación explícita al usuario antes de llamar a agendar_cita."
    )


@mcp.prompt()
def resumen_agenda(sucursal: str, fecha: str) -> str:
    """Resume la agenda del día: citas, espacios libres y asistencia."""
    require_roles("farmaceutico", "gerente")
    return (
        f"Consulta agenda_sucursal(sucursal='{sucursal}', fecha='{fecha}') y presenta un resumen claro: "
        "total de citas confirmadas, canceladas, asistencias registradas y horarios con mayor demanda."
    )


# =============================================================================
# App ASGI Streamable HTTP (/mcp) con Middleware JWT
# =============================================================================


def create_app():
    app = mcp.streamable_http_app()
    app.add_middleware(JWTAuthMiddleware)
    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8005")))
