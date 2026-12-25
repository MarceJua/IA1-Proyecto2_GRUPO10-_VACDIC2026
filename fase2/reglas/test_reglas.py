"""Pruebas automatizadas del Módulo 12 · Reglas de Asociación (HU-13).

Valida:
1. Parámetros de configuración y rechazo de valores inválidos.
2. División estrictamente temporal sin fuga de datos del futuro.
3. Minado parametrizado con FP-Growth y Apriori descartando estrictamente lift <= 1.
4. Reglas de negocio: 0 productos con receta y 0 sin existencias recomendados al rol cliente.
5. Evaluación temporal @5 superando a la línea base de más vendidos.
6. Generación dinámica de >= 3 combos, regla sorprendente y exportación de reglas.json + metrics.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from fase2.reglas.reglas import (
    Config,
    construir_catalogo_productos,
    dividir_temporal,
    ejecutar_pipeline,
    enriquecer_reglas_con_negocio,
    minar_reglas,
    preparar_transacciones,
    recomendar_para_rol,
)


def _datos_sinteticos() -> dict[str, pd.DataFrame]:
    """Construye una BD sintética realista con patrones fuertes, producto con receta y producto agotado."""
    productos = pd.DataFrame(
        [
            {"producto_id": 1, "nombre": "Prod_Gripe_A", "principio_activo": "pa_1", "presentacion": "caja x 10", "categoria": "antigripal", "precio_venta": 40.0, "costo": 18.0, "requiere_receta": False},
            {"producto_id": 2, "nombre": "Prod_Panuelos_B", "principio_activo": "no aplica", "presentacion": "caja x 100", "categoria": "cuidado personal", "precio_venta": 16.0, "costo": 6.0, "requiere_receta": False},
            {"producto_id": 3, "nombre": "Prod_Jarabe_C", "principio_activo": "pa_3", "presentacion": "frasco 120ml", "categoria": "antigripal", "precio_venta": 48.0, "costo": 22.0, "requiere_receta": False},
            {"producto_id": 4, "nombre": "Prod_Gastro_D", "principio_activo": "pa_4", "presentacion": "sobre 1L", "categoria": "gastrointestinal", "precio_venta": 12.0, "costo": 4.0, "requiere_receta": False},
            {"producto_id": 5, "nombre": "Prod_Gastro_E", "principio_activo": "pa_5", "presentacion": "tabs x 12", "categoria": "gastrointestinal", "precio_venta": 28.0, "costo": 10.0, "requiere_receta": False},
            {"producto_id": 6, "nombre": "Prod_Vitamina_F", "principio_activo": "pa_6", "presentacion": "tabs x 10", "categoria": "vitaminas", "precio_venta": 36.0, "costo": 15.0, "requiere_receta": False},
            {"producto_id": 7, "nombre": "Prod_Vitamina_G", "principio_activo": "pa_7", "presentacion": "tabs x 10", "categoria": "vitaminas", "precio_venta": 44.0, "costo": 19.0, "requiere_receta": False},
            {"producto_id": 8, "nombre": "Prod_Receta_H", "principio_activo": "pa_8", "presentacion": "caps x 21", "categoria": "antibiotico", "precio_venta": 60.0, "costo": 25.0, "requiere_receta": True},
            {"producto_id": 9, "nombre": "Prod_SinStock_I", "principio_activo": "pa_9", "presentacion": "tubo 50ml", "categoria": "dermatologia", "precio_venta": 50.0, "costo": 20.0, "requiere_receta": False},
            {"producto_id": 10, "nombre": "Prod_Popular_J", "principio_activo": "pa_10", "presentacion": "tabs x 20", "categoria": "analgesico", "precio_venta": 15.0, "costo": 6.0, "requiere_receta": False},
            {"producto_id": 11, "nombre": "Prod_Popular_K", "principio_activo": "pa_11", "presentacion": "tabs x 20", "categoria": "analgesico", "precio_venta": 20.0, "costo": 8.0, "requiere_receta": False},
            {"producto_id": 12, "nombre": "Prod_Popular_L", "principio_activo": "pa_12", "presentacion": "tabs x 10", "categoria": "antialergico", "precio_venta": 18.0, "costo": 7.0, "requiere_receta": False},
        ]
    )

    # Inventario: Prod_SinStock_I tiene 0 existencias en la última foto; el resto tiene stock
    inv_rows = []
    for pid in range(1, 13):
        inv_rows.append({"producto_id": pid, "sucursal_id": 1, "fecha": "2026-01-01", "existencias": 30})
        inv_rows.append(
            {
                "producto_id": pid,
                "sucursal_id": 1,
                "fecha": "2026-10-01",
                "existencias": 0 if pid == 9 else 50,
            }
        )
    inventario = pd.DataFrame(inv_rows)

    sucursal = pd.DataFrame(
        [{"sucursal_id": 1, "nombre": "Sucursal Central", "region": "Metropolitana", "estado": "abierta"}]
    )
    promocion = pd.DataFrame(
        [
            {
                "promocion_id": 1,
                "nombre": "Promo Vitaminas",
                "producto_id": 6,
                "categoria": None,
                "sucursal_id": None,
                "fecha_inicio": "2026-05-01",
                "fecha_fin": "2026-06-30",
                "descuento_pct": 25.0,
            }
        ]
    )

    # Generar 240 días de transacciones (train antiguo + últimas 8 semanas test)
    fechas = pd.date_range("2026-02-01", periods=240, freq="D")
    ventas_rows = []
    detalle_rows = []
    vid = 1

    def agregar_venta(fecha: pd.Timestamp, pids: list[int]) -> None:
        nonlocal vid
        ventas_rows.append(
            {"venta_id": vid, "fecha": fecha, "sucursal_id": 1, "cliente_id": 1, "total": 50.0}
        )
        for pid in pids:
            detalle_rows.append(
                {"venta_id": vid, "producto_id": pid, "cantidad": 1, "precio_unitario": 25.0, "descuento": 0.0}
            )
        vid += 1

    for i, fecha in enumerate(fechas):
        # Compras individuales frecuentes de populares (para que dominen el top más vendidos)
        agregar_venta(fecha, [10])
        agregar_venta(fecha, [11])
        agregar_venta(fecha, [12])
        # Pares con fuerte asociación real (lift alto)
        if i % 2 == 0:
            agregar_venta(fecha, [1, 2])      # Antigripal + Pañuelos (categorías distintas)
            agregar_venta(fecha, [4, 5])      # Gastro D + Gastro E
        if i % 3 == 0:
            agregar_venta(fecha, [1, 3])      # Antigripal + Jarabe
            agregar_venta(fecha, [6, 7])      # Vitamina F + Vitamina G
            agregar_venta(fecha, [4, 8])      # Gastro D + Receta H (debe filtrarse para cliente!)
            agregar_venta(fecha, [6, 9])      # Vitamina F + SinStock I (debe filtrarse para cliente!)

    return {
        "venta": pd.DataFrame(ventas_rows),
        "detalle_venta": pd.DataFrame(detalle_rows),
        "producto": productos,
        "inventario": inventario,
        "sucursal": sucursal,
        "promocion": promocion,
        "reporte_epidemiologico": pd.DataFrame(),
    }


def test_validacion_config_rechaza_parametros_invalidos():
    with pytest.raises(ValueError):
        Config(algoritmo="invalido").validar()
    with pytest.raises(ValueError):
        Config(nivel_canasta="invalido").validar()
    with pytest.raises(ValueError):
        Config(min_lift=0.8).validar()
    with pytest.raises(ValueError):
        Config(min_soporte=1.5).validar()


def test_division_temporal_estricta_sin_fuga_de_futuro():
    datos = _datos_sinteticos()
    canastas = preparar_transacciones(datos, nivel_canasta="producto")
    train, test, corte = dividir_temporal(canastas, semanas_prueba=8)

    assert not train.empty and not test.empty
    assert (train["fecha"] < corte).all()
    assert (test["fecha"] >= corte).all()
    assert set(train["venta_id"]).isdisjoint(set(test["venta_id"]))


@pytest.mark.parametrize("algoritmo", ["fpgrowth", "apriori"])
def test_minado_reglas_parametrizado_y_lift_mayor_a_1(algoritmo):
    datos = _datos_sinteticos()
    canastas = preparar_transacciones(datos, nivel_canasta="producto")
    reglas, conteos = minar_reglas(
        canastas["items"].tolist(),
        algoritmo=algoritmo,
        min_soporte=0.02,
        min_confianza=0.25,
        min_lift=1.0,
    )
    assert not reglas.empty
    assert conteos["reglas_lift_gt_1"] == len(reglas)
    assert (reglas["lift"] > 1.0).all()


def test_reglas_negocio_cero_receta_y_cero_sin_stock_para_cliente():
    datos = _datos_sinteticos()
    catalogo = construir_catalogo_productos(datos)
    canastas = preparar_transacciones(datos, nivel_canasta="producto")
    reglas_df, _ = minar_reglas(
        canastas["items"].tolist(),
        algoritmo="fpgrowth",
        min_soporte=0.02,
        min_confianza=0.20,
        min_lift=1.0,
    )
    reglas_json = enriquecer_reglas_con_negocio(reglas_df, catalogo, nivel_canasta="producto")

    # Para gerente existen reglas hacia Prod_Receta_H (con receta) y Prod_SinStock_I (agotado)
    recs_gerente_gastro = recomendar_para_rol(reglas_json, "Prod_Gastro_D", rol="gerente", n=5)
    recs_gerente_vit = recomendar_para_rol(reglas_json, "Prod_Vitamina_F", rol="gerente", n=5)
    assert any(r["producto"] == "Prod_Receta_H" for r in recs_gerente_gastro)
    assert any(r["producto"] == "Prod_SinStock_I" for r in recs_gerente_vit)

    # Para cliente: CERO productos con receta y CERO sin disponibilidad
    for prod in catalogo["nombre"].tolist():
        recs_cliente = recomendar_para_rol(reglas_json, prod, rol="cliente", n=5)
        for rec in recs_cliente:
            assert rec["requiere_receta"] is False, f"Fuga de producto con receta: {rec}"
            assert rec["disponible"] is True, f"Fuga de producto sin disponibilidad: {rec}"


def test_pipeline_completo_supera_linea_base_y_exporta_json(tmp_path: Path):
    datos = _datos_sinteticos()
    cfg = Config(
        algoritmo="fpgrowth",
        min_soporte=0.02,
        min_confianza=0.20,
        min_lift=1.0,
        semanas_prueba=8,
        top_k=5,
        min_combos=3,
        directorio_salida=str(tmp_path),
    )
    res = ejecutar_pipeline(datos, config=cfg, guardar_artefactos=True)

    # 1. Evaluación temporal supera claramente a la línea base de más vendidos (>= 20%)
    ev = res["metrics"]["evaluacion_temporal"]
    assert ev["supera_linea_base"] is True
    assert ev["mejora_relativa_hit_rate_pct"] >= 20.0

    # 2. Al menos 3 combos seguros (sin receta y disponibles) con lift > 1 y margen positivo
    combos = res["reglas"]["combos_propuestos"]
    assert len(combos) >= 3
    for combo in combos:
        assert combo["lift"] > 1.0
        assert combo["requiere_receta"] is False
        assert combo["disponible"] is True
        assert combo["margen_combo_q"] > 0

    # 3. Regla sorprendente explicada
    assert res["reglas"]["regla_sorprendente"] is not None
    assert len(res["reglas"]["regla_sorprendente"]["explicacion"]) > 20

    # 4. Artefactos JSON válidos en disco
    p_reglas = tmp_path / "reglas.json"
    p_metrics = tmp_path / "metrics.json"
    assert p_reglas.exists() and p_metrics.exists()

    reglas_disk = json.loads(p_reglas.read_text(encoding="utf-8"))
    metrics_disk = json.loads(p_metrics.read_text(encoding="utf-8"))
    assert reglas_disk["version_formato"] == 1
    assert all(r["lift"] > 1.0 for r in reglas_disk["reglas"])
    assert metrics_disk["archivo_reglas"] == "reglas.json"

    # Verificar índice cliente_seguro en disco: 0 receta y 0 agotados
    for entrada in reglas_disk["productos_relacionados_index"].values():
        for rec in entrada["cliente_seguro"]:
            assert rec["requiere_receta"] is False
            assert rec["disponible"] is True


def test_soporta_nivel_categoria_y_principio_activo(tmp_path: Path):
    datos = _datos_sinteticos()
    for nivel in ("principio_activo", "categoria"):
        cfg = Config(
            nivel_canasta=nivel,
            min_soporte=0.02,
            min_confianza=0.15,
            directorio_salida=str(tmp_path / nivel),
        )
        res = ejecutar_pipeline(datos, config=cfg, guardar_artefactos=False)
        assert res["metrics"]["nivel_canasta"] == nivel
        assert res["metrics"]["resumen_canastas"]["total_canastas"] > 0
