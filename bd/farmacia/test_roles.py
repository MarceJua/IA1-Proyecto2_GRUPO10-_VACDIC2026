"""Pruebas de permisos de roles.sql (capa 3). Requieren la base farmacia cargada + roles.sql."""
import os

import psycopg
import pytest
from psycopg import errors

HOST = os.getenv("FARMACIA_TEST_HOST", "localhost")
PORT = os.getenv("FARMACIA_TEST_PORT", "5433")
DBNAME = os.getenv("FARMACIA_TEST_DB", "farmacia")

PASSWORDS = {
    "robotin_cliente": "cliente_dev_pass",
    "robotin_farmaceutico": "farmaceutico_dev_pass",
    "robotin_gerente": "gerente_dev_pass",
    "robotin_auth": "auth_dev_pass",
}


def conectar(rol):
    return psycopg.connect(
        host=HOST, port=PORT, dbname=DBNAME, user=rol, password=PASSWORDS[rol], autocommit=True
    )


def leer(rol, sql):
    with conectar(rol) as c:
        return c.execute(sql).fetchall()


def debe_negar(rol, sql):
    with conectar(rol) as c:
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(sql)


# --- Cliente --------------------------------------------------------------

def test_cliente_ve_catalogo_publico():
    filas = leer("robotin_cliente", "SELECT nombre, presentacion, precio_venta, disponible FROM v_catalogo_publico")
    assert len(filas) > 0
    assert all(isinstance(f[3], bool) for f in filas)


@pytest.mark.parametrize(
    "tabla",
    ["venta", "detalle_venta", "cliente", "producto", "inventario", "usuario_app", "promocion",
     "v_catalogo_completo", "v_inventario_actual"],
)
def test_cliente_no_lee_nada_mas(tabla):
    debe_negar("robotin_cliente", f"SELECT * FROM farmacia.{tabla} LIMIT 1")


def test_cliente_catalogo_no_expone_costo_ni_existencias():
    with conectar("robotin_cliente") as c:
        cols = [d.name for d in c.execute("SELECT * FROM v_catalogo_publico LIMIT 1").description]
    assert "costo" not in cols and "existencias" not in cols


# --- Farmacéutico ---------------------------------------------------------

def test_farmaceutico_ve_catalogo_e_inventario():
    assert len(leer("robotin_farmaceutico", "SELECT * FROM v_catalogo_completo")) > 0
    assert len(leer("robotin_farmaceutico", "SELECT * FROM v_inventario_actual")) > 0
    assert len(leer("robotin_farmaceutico", "SELECT * FROM enfermedad")) > 0


@pytest.mark.parametrize("tabla", ["venta", "detalle_venta", "cliente", "producto", "usuario_app", "promocion"])
def test_farmaceutico_no_ve_ventas_clientes_ni_costos(tabla):
    debe_negar("robotin_farmaceutico", f"SELECT * FROM farmacia.{tabla} LIMIT 1")


# --- Gerente --------------------------------------------------------------

@pytest.mark.parametrize("tabla", ["venta", "detalle_venta", "cliente", "producto", "promocion", "inventario"])
def test_gerente_lee_todo(tabla):
    assert len(leer("robotin_gerente", f"SELECT * FROM farmacia.{tabla} LIMIT 1")) == 1


def test_gerente_no_lee_cuentas():
    debe_negar("robotin_gerente", "SELECT * FROM farmacia.usuario_app LIMIT 1")


# --- Auth -----------------------------------------------------------------

def test_auth_solo_lee_usuario_app():
    assert len(leer("robotin_auth", "SELECT usuario, rol FROM farmacia.usuario_app")) > 0
    debe_negar("robotin_auth", "SELECT * FROM farmacia.venta LIMIT 1")
    debe_negar("robotin_auth", "SELECT * FROM farmacia.producto LIMIT 1")


# --- Solo lectura y sin privilegios --------------------------------------

ESCRITURAS = [
    "INSERT INTO farmacia.sucursal (nombre, region, fecha_apertura) VALUES ('x','x',now())",
    "UPDATE farmacia.sucursal SET nombre = 'x'",
    "DELETE FROM farmacia.sucursal",
    "TRUNCATE farmacia.sucursal",
    "DROP TABLE farmacia.venta",
    "CREATE TABLE farmacia.hack (id int)",
]


@pytest.mark.parametrize("rol", list(PASSWORDS))
@pytest.mark.parametrize("sql", ESCRITURAS)
def test_ningun_rol_escribe(rol, sql):
    with conectar(rol) as c:
        with pytest.raises((errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)):
            c.execute(sql)


@pytest.mark.parametrize("rol", list(PASSWORDS))
def test_roles_sin_privilegios_ni_propiedad(rol):
    with conectar(rol) as c:
        sup, = c.execute("SELECT rolsuper OR rolcreaterole OR rolcreatedb FROM pg_roles WHERE rolname = current_user").fetchone()
        duenos, = c.execute("SELECT count(*) FROM pg_tables WHERE tableowner = current_user").fetchone()
    assert sup is False
    assert duenos == 0
