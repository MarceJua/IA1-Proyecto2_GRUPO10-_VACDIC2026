import os

import psycopg
import pytest
from psycopg import errors

DB_URL = os.getenv(
    "CITAS_TEST_DB_URL",
    "postgresql://robotin_citas:citas_dev_pass@localhost:5434/citas",
)


@pytest.fixture
def conn():
    with psycopg.connect(DB_URL) as c:
        yield c


def test_sin_contexto_no_ve_nada(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM cita;")
        assert cur.fetchone()[0] == 0


def test_rls_cliente_solo_ve_y_modifica_sus_citas(conn):
    # Cliente 15 agenda una cita
    with conn.transaction():
        conn.execute("SET LOCAL app.rol = 'cliente';")
        conn.execute("SET LOCAL app.cliente_id = '15';")
        row = conn.execute(
            """
            INSERT INTO cita (cliente_id, servicio_id, sucursal_id, inicio, fin)
            VALUES (15, 1, 1, '2026-12-28 09:00-06', '2026-12-28 09:30-06')
            RETURNING id;
            """
        ).fetchone()
        cita_c15 = row[0]

    # Cliente 20 NO puede ver la cita del cliente 15
    with conn.transaction():
        conn.execute("SET LOCAL app.rol = 'cliente';")
        conn.execute("SET LOCAL app.cliente_id = '20';")
        filas = conn.execute("SELECT id FROM cita;").fetchall()
        assert all(f[0] != cita_c15 for f in filas)

        # Cliente 20 NO puede cancelar la cita del cliente 15
        res = conn.execute(
            "UPDATE cita SET estado = 'cancelada' WHERE id = %s;", (cita_c15,)
        )
        assert res.rowcount == 0

    # Cliente 20 NO puede insertar a nombre del cliente 15
    with pytest.raises(errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL app.rol = 'cliente';")
            conn.execute("SET LOCAL app.cliente_id = '20';")
            conn.execute(
                """
                INSERT INTO cita (cliente_id, servicio_id, sucursal_id, inicio, fin)
                VALUES (15, 1, 1, '2026-12-28 11:00-06', '2026-12-28 11:30-06');
                """
            )


def test_exclude_impide_doble_reserva(conn):
    # Misma sucursal (1) y horario traslapado con la cita de las 09:00-09:30
    with pytest.raises(errors.ExclusionViolation):
        with conn.transaction():
            conn.execute("SET LOCAL app.rol = 'cliente';")
            conn.execute("SET LOCAL app.cliente_id = '20';")
            conn.execute(
                """
                INSERT INTO cita (cliente_id, servicio_id, sucursal_id, inicio, fin)
                VALUES (20, 1, 1, '2026-12-28 09:15-06', '2026-12-28 09:45-06');
                """
            )


def test_rls_farmaceutico_solo_su_sucursal(conn):
    with conn.transaction():
        conn.execute("SET LOCAL app.rol = 'farmaceutico';")
        conn.execute("SET LOCAL app.sucursal_id = '2';")
        filas = conn.execute("SELECT id FROM cita WHERE sucursal_id = 1;").fetchall()
        assert len(filas) == 0


def test_rls_gerente_solo_lectura(conn):
    with conn.transaction():
        conn.execute("SET LOCAL app.rol = 'gerente';")
        filas = conn.execute("SELECT id FROM cita;").fetchall()
        assert len(filas) >= 1

    with pytest.raises(errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL app.rol = 'gerente';")
            conn.execute(
                """
                INSERT INTO cita (cliente_id, servicio_id, sucursal_id, inicio, fin)
                VALUES (99, 1, 1, '2026-12-29 10:00-06', '2026-12-29 10:30-06');
                """
            )
