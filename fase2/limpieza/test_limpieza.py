import pandas as pd
import pytest

from fase2.limpieza.limpiador import (
    limpiar_cliente,
    limpiar_dataset,
    limpiar_detalle_venta,
    limpiar_producto,
    limpiar_venta,
    normalizar_booleano,
    normalizar_genero,
    normalizar_nombre_laboratorio,
    parsear_fecha_nacimiento,
)


def test_normalizar_laboratorios():
    assert normalizar_nombre_laboratorio("Genfar S.A.") == "Genfar"
    assert normalizar_nombre_laboratorio("GENFAR") == "Genfar"
    assert normalizar_nombre_laboratorio("Pfizer Inc.") == "Pfizer"
    assert normalizar_nombre_laboratorio("PFIZER") == "Pfizer"
    assert (
        normalizar_nombre_laboratorio("Stark Industries Farma")
        == "Stark Industries Farma"
    )


def test_normalizar_booleanos_y_genero():
    for val in ["1", "Sí", "true", "TRUE", True]:
        assert normalizar_booleano(val) is True
    for val in ["0", "No", "false", "FALSE", False]:
        assert normalizar_booleano(val) is False

    assert normalizar_genero("hombre") == "M"
    assert normalizar_genero("Masculino") == "M"
    assert normalizar_genero("mujer") == "F"
    assert normalizar_genero("f") == "F"


def test_parseo_fechas_nacimiento_y_imposibles():
    dt1, corr1, imp1 = parsear_fecha_nacimiento("14-08-50", anio_max=2026)
    assert dt1 == pd.Timestamp("1950-08-14")
    assert corr1 is True and imp1 is False

    dt2, corr2, imp2 = parsear_fecha_nacimiento("16/10/1952", anio_max=2026)
    assert dt2 == pd.Timestamp("1952-10-16")
    assert corr2 is True and imp2 is False

    dt3, _, imp3 = parsear_fecha_nacimiento("1900-01-01", anio_max=2026)
    assert pd.isna(dt3) and imp3 is True


def test_duplicados_logicos_cliente_y_nulos():
    df = pd.DataFrame(
        [
            {
                "cliente_id": "2",
                "nombre": "Andrea Pérez",
                "genero": "F",
                "fecha_nacimiento": "16/10/1952",
                "correo": "",
                "municipio": None,
                "afiliado_lealtad": "No",
                "fecha_registro": "2025-07-03",
            },
            {
                "cliente_id": "2",
                "nombre": "ANDREA PÉREZ",
                "genero": "F",
                "fecha_nacimiento": "16/10/1952",
                "correo": "",
                "municipio": None,
                "afiliado_lealtad": "No",
                "fecha_registro": "2025-07-03",
            },
        ]
    )
    limpio, rep = limpiar_cliente(df)
    assert len(limpio) == 1
    assert rep["duplicados_logicos_eliminados"] == 1
    assert limpio.loc[0, "municipio"] == "Desconocido"
    assert pd.isna(limpio.loc[0, "correo"])


def test_atipicos_producto_y_detalle():
    prod = pd.DataFrame(
        [
            {
                "producto_id": "4",
                "nombre": "Ibuprofeno",
                "principio_activo": "ibuprofeno",
                "laboratorio": "Pfizer Inc.",
                "presentacion": "tab 400mg",
                "categoria": "ANALGÉSICO",
                "precio_venta": "0",
                "costo": "6.00",
                "requiere_receta": "0",
            },
            {
                "producto_id": "7",
                "nombre": "Pañuelos",
                "principio_activo": "no aplica",
                "laboratorio": "GENFAR",
                "presentacion": "caja",
                "categoria": "cuidado personal",
                "precio_venta": "1400.0",
                "costo": "6.00",
                "requiere_receta": "false",
            },
        ]
    )
    det = pd.DataFrame(
        [
            {
                "detalle_id": "1",
                "venta_id": "1",
                "producto_id": "4",
                "cantidad": "2",
                "precio_unitario": "15.0",
                "descuento": "0",
            },
            {
                "detalle_id": "2",
                "venta_id": "2",
                "producto_id": "7",
                "cantidad": "1",
                "precio_unitario": "14.0",
                "descuento": "0",
            },
            {
                "detalle_id": "3",
                "venta_id": "3",
                "producto_id": "4",
                "cantidad": "-2",
                "precio_unitario": "15.0",
                "descuento": "0",
            },
            {
                "detalle_id": "4",
                "venta_id": "4",
                "producto_id": "4",
                "cantidad": "999",
                "precio_unitario": "15.0",
                "descuento": "0",
            },
            {
                "detalle_id": "5",
                "venta_id": "5",
                "producto_id": "4",
                "cantidad": "1",
                "precio_unitario": "0",
                "descuento": "0",
            },
        ]
    )
    prod_l, rep_p = limpiar_producto(prod, df_detalle_raw=det)
    assert prod_l.loc[prod_l["producto_id"] == 4, "precio_venta"].iloc[0] == 15.0
    assert prod_l.loc[prod_l["producto_id"] == 7, "precio_venta"].iloc[0] == 14.0
    assert rep_p["atipicos_tratados"] == 2

    det_l, rep_d = limpiar_detalle_venta(det, df_producto_limpio=prod_l)
    # Se excluyen detalle_id 3 (-2) y 4 (999); se imputa precio de detalle_id 5
    assert list(det_l["detalle_id"]) == [1, 2, 5]
    assert det_l.loc[det_l["detalle_id"] == 5, "precio_unitario"].iloc[0] == 15.0
    assert rep_d["atipicos_tratados"] == 3


def test_venta_duplicados_fechas_y_recalculo_total():
    det_limpio = pd.DataFrame(
        [
            {
                "detalle_id": 1,
                "venta_id": 10,
                "producto_id": 1,
                "cantidad": 2,
                "precio_unitario": 20.0,
                "descuento": 10.0,
            }
        ]
    )
    ven = pd.DataFrame(
        [
            {
                "venta_id": "10",
                "fecha": "03/10/2025 18:29",
                "sucursal_id": "1",
                "cliente_id": None,
                "total": None,
            },
            {
                "venta_id": "10",
                "fecha": "03/10/2025 18:29",
                "sucursal_id": "1",
                "cliente_id": None,
                "total": None,
            },
            {
                "venta_id": "11",
                "fecha": "2025-10-03T18:30:00",
                "sucursal_id": None,
                "cliente_id": "5",
                "total": "50.0",
            },
            {
                "venta_id": "12",
                "fecha": "2025-10-03 18:30:00",
                "sucursal_id": "1",
                "cliente_id": "5",
                "total": "50.0",
            },
            {
                "venta_id": "13",
                "fecha": "2025-10-03 18:30:20",
                "sucursal_id": "1",
                "cliente_id": "5",
                "total": "50.0",
            },
        ]
    )
    ven_l, rep_v = limpiar_venta(ven, df_detalle_limpio=det_limpio)
    assert rep_v["duplicados_exactos_eliminados"] == 1
    assert rep_v["duplicados_logicos_eliminados"] == 1  # venta 13 a 20s de venta 12
    assert list(ven_l["venta_id"]) == [10, 12]
    assert ven_l.loc[ven_l["venta_id"] == 10, "total"].iloc[0] == 36.0  # 2 * 20 * 0.9


def test_datos_limpios_no_se_alteran():
    tablas = {
        "sucursal": pd.DataFrame(
            [
                {
                    "sucursal_id": "1",
                    "nombre": "Zona 1",
                    "region": "Metropolitana",
                    "fecha_apertura": "2020-01-01",
                    "estado": "abierta",
                }
            ]
        ),
        "producto": pd.DataFrame(
            [
                {
                    "producto_id": "1",
                    "nombre": "Aspirina",
                    "principio_activo": "ácido acetilsalicílico",
                    "laboratorio": "Bayer",
                    "presentacion": "tab x 20",
                    "categoria": "analgésico",
                    "precio_venta": "28.00",
                    "costo": "15.00",
                    "requiere_receta": "false",
                }
            ]
        ),
        "cliente": pd.DataFrame(
            [
                {
                    "cliente_id": "1",
                    "nombre": "Ana López",
                    "genero": "F",
                    "fecha_nacimiento": "1995-05-10",
                    "correo": "ana@ejemplo.gt",
                    "municipio": "Mixco",
                    "afiliado_lealtad": "true",
                    "fecha_registro": "2025-08-01",
                }
            ]
        ),
        "detalle_venta": pd.DataFrame(
            [
                {
                    "detalle_id": "1",
                    "venta_id": "1",
                    "producto_id": "1",
                    "cantidad": "2",
                    "precio_unitario": "28.00",
                    "descuento": "0.00",
                }
            ]
        ),
        "venta": pd.DataFrame(
            [
                {
                    "venta_id": "1",
                    "fecha": "2025-09-01 10:00:00",
                    "sucursal_id": "1",
                    "cliente_id": "1",
                    "total": "56.00",
                }
            ]
        ),
    }
    limpias, rep = limpiar_dataset(tablas)
    for nombre in tablas:
        assert len(limpias[nombre]) == 1
        assert rep[nombre]["duplicados_exactos_eliminados"] == 0
        assert rep[nombre]["duplicados_logicos_eliminados"] == 0
        assert rep[nombre]["atipicos_tratados"] == 0
