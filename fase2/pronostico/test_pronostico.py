"""Pruebas unitarias para el Módulo 10 (fase2/pronostico/pronostico.py).

Se ejecutan 100% en memoria con datos sintéticos que respetan el esquema `farmacia`,
sin requerir base de datos externa en CI.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import mean_absolute_error, root_mean_squared_error

from fase2.pronostico import pronostico as pr


def construir_datos_sinteticos(n_semanas: int = 36, semilla: int = 7, con_quiebres: bool = True) -> dict[str, pd.DataFrame]:
    """Genera un dataset sintético completo con las 10 tablas del esquema `farmacia`.

    Cuando `con_quiebres=True`, inyecta explícitamente los 4 tipos de quiebres:
    1. Brote epidemiológico de IRA en región Occidente (semanas 10-13) -> alza en antigripal.
    2. Desabasto de laboratorio en Producto 1 marca (semanas 16-19) -> caída a 0 + alza en genérico equivalente (Producto 2).
    3. Promoción de 30% en Producto 3 vitaminas (semanas 22-24) -> alza sostenida.
    4. Remodelación en Sucursal 2 (semanas 26-28) -> cierre temporal / caída a 0.
    """
    rng = np.random.default_rng(semilla)
    inicio = pd.Timestamp("2025-06-02")  # lunes
    semanas = [inicio + pd.Timedelta(weeks=w) for w in range(n_semanas)]

    laboratorio = pd.DataFrame([
        {"laboratorio_id": 1, "nombre": "LabMarca", "tipo": "marca"},
        {"laboratorio_id": 2, "nombre": "LabGenerico", "tipo": "generico"},
    ])

    producto = pd.DataFrame([
        {
            "producto_id": 1, "nombre": "Analgesico Marca", "principio_activo": "compuesto_a",
            "laboratorio_id": 1, "presentacion": "Caja 20", "categoria": "analgesico",
            "precio_venta": 30.0, "costo": 15.0, "requiere_receta": False,
        },
        {
            "producto_id": 2, "nombre": "Analgesico Generico", "principio_activo": "compuesto_a",
            "laboratorio_id": 2, "presentacion": "Caja 20", "categoria": "analgesico",
            "precio_venta": 12.0, "costo": 5.0, "requiere_receta": False,
        },
        {
            "producto_id": 3, "nombre": "Suplemento C", "principio_activo": "vitamina_c",
            "laboratorio_id": 2, "presentacion": "Frasco 30", "categoria": "vitaminas",
            "precio_venta": 40.0, "costo": 18.0, "requiere_receta": False,
        },
        {
            "producto_id": 4, "nombre": "Jarabe Respiratorio", "principio_activo": "dextrometorfano",
            "laboratorio_id": 1, "presentacion": "Frasco 120ml", "categoria": "antigripal",
            "precio_venta": 45.0, "costo": 20.0, "requiere_receta": False,
        },
    ])

    sucursal = pd.DataFrame([
        {"sucursal_id": 1, "nombre": "Central", "region": "Metropolitana", "fecha_apertura": pd.Timestamp("2020-01-01"), "estado": "abierta"},
        {"sucursal_id": 2, "nombre": "Norte", "region": "Metropolitana", "fecha_apertura": pd.Timestamp("2020-06-01"), "estado": "abierta"},
        {"sucursal_id": 3, "nombre": "Altiplano", "region": "Occidente", "fecha_apertura": pd.Timestamp("2021-01-01"), "estado": "abierta"},
    ])

    # Eventos de contexto
    if con_quiebres:
        promo_ini, promo_fin = semanas[22], semanas[24] + pd.Timedelta(days=6)
        promocion = pd.DataFrame([{
            "promocion_id": 1, "nombre": "Promo Defensas", "producto_id": 3, "categoria": None,
            "sucursal_id": None, "fecha_inicio": promo_ini, "fecha_fin": promo_fin, "descuento_pct": 30.0,
        }])
        ev_ini, ev_fin = semanas[26], semanas[28] + pd.Timedelta(days=6)
        evento_sucursal = pd.DataFrame([{
            "evento_id": 1, "sucursal_id": 2, "tipo": "remodelacion",
            "fecha_inicio": ev_ini, "fecha_fin": ev_fin, "descripcion": "Remodelación integral de sede",
        }])
    else:
        promocion = pd.DataFrame(columns=[
            "promocion_id", "nombre", "producto_id", "categoria", "sucursal_id",
            "fecha_inicio", "fecha_fin", "descuento_pct",
        ])
        evento_sucursal = pd.DataFrame(columns=[
            "evento_id", "sucursal_id", "tipo", "fecha_inicio", "fecha_fin", "descripcion",
        ])

    # Reporte epidemiológico semanal por región
    rep_rows = []
    rid = 1
    for w_idx, sem in enumerate(semanas):
        for reg in ("Metropolitana", "Occidente"):
            base_ira = 300 if reg == "Metropolitana" else 220
            ira = base_ira + int(rng.integers(-15, 16))
            if con_quiebres and reg == "Occidente" and 10 <= w_idx <= 13:
                ira = 1100 + int(rng.integers(-40, 41))
            rep_rows.append({"reporte_id": rid, "region": reg, "semana_inicio": sem, "casos_ira": ira})
            rid += 1
    reporte_epidemiologico = pd.DataFrame(rep_rows)

    # Inventario y abastecimiento
    inv_rows, ab_rows = [], []
    inv_id, ab_id = 1, 1
    for w_idx, sem in enumerate(semanas):
        for sid in (1, 2, 3):
            for pid, lab_id in [(1, 1), (2, 2), (3, 2), (4, 1)]:
                en_desabasto = con_quiebres and pid == 1 and 16 <= w_idx <= 19
                if en_desabasto:
                    exist = 0
                elif pid == 4 and sid == 3:
                    # Inventario bajo en última semana para forzar pedido > 0
                    exist = 5 if w_idx == n_semanas - 1 else 60
                else:
                    # Inventario alto en otros productos para verificar pedido == 0 (nunca negativo)
                    exist = 200
                inv_rows.append({
                    "inventario_id": inv_id, "producto_id": pid, "sucursal_id": sid,
                    "fecha": sem, "existencias": exist,
                })
                inv_id += 1

                if w_idx % 2 == 0:
                    estado_ab = "no_surtido" if en_desabasto else "entregado"
                    ab_rows.append({
                        "abastecimiento_id": ab_id, "laboratorio_id": lab_id,
                        "producto_id": pid, "sucursal_id": sid,
                        "fecha_pedido": sem,
                        "fecha_entrega": pd.NaT if en_desabasto else sem + pd.Timedelta(days=3),
                        "cantidad_pedida": 50,
                        "cantidad_entregada": 0 if en_desabasto else 50,
                        "estado": estado_ab,
                    })
                    ab_id += 1

    inventario = pd.DataFrame(inv_rows)
    abastecimiento = pd.DataFrame(ab_rows)

    # Ventas y detalle_venta con patrón claro + los 4 quiebres
    precios = dict(zip(producto["producto_id"], producto["precio_venta"]))
    ventas_rows, det_rows = [], []
    venta_id, det_id = 1, 1

    for w_idx, sem in enumerate(semanas):
        estacional = 1.0 + 0.15 * np.sin(2.0 * np.pi * (w_idx % 52) / 52.0)
        for sid in (1, 2, 3):
            suc_cerrada = con_quiebres and sid == 2 and 26 <= w_idx <= 28
            for pid in (1, 2, 3, 4):
                base = {1: 8.0, 2: 7.0, 3: 6.0, 4: 10.0}[pid] * estacional
                desc = 0.0

                if suc_cerrada:
                    unidades = 0
                elif con_quiebres and pid == 1 and 16 <= w_idx <= 19:
                    unidades = 0
                else:
                    if con_quiebres and pid == 2 and 16 <= w_idx <= 19:
                        base *= 2.8  # sustitución por desabasto de producto 1
                    if con_quiebres and pid == 3 and 22 <= w_idx <= 24:
                        base *= 3.0  # efecto promoción
                        desc = 30.0
                    if con_quiebres and pid == 4 and sid == 3 and 10 <= w_idx <= 13:
                        base *= 3.2  # brote IRA en Occidente
                    unidades = max(1, int(round(base + rng.normal(0, 0.8))))

                if unidades > 0:
                    # Dividir en transacciones dentro de la semana (lunes y jueves)
                    u1 = unidades // 2
                    u2 = unidades - u1
                    for offset_d, cant in ((0, u1), (3, u2)):
                        if cant <= 0:
                            continue
                        pu = precios[pid]
                        total = round(cant * pu * (1.0 - desc / 100.0), 2)
                        ventas_rows.append({
                            "venta_id": venta_id,
                            "fecha": sem + pd.Timedelta(days=offset_d, hours=10),
                            "sucursal_id": sid,
                            "cliente_id": 1,
                            "total": total,
                        })
                        det_rows.append({
                            "detalle_id": det_id,
                            "venta_id": venta_id,
                            "producto_id": pid,
                            "cantidad": cant,
                            "precio_unitario": pu,
                            "descuento": desc,
                        })
                        venta_id += 1
                        det_id += 1

    return {
        "venta": pd.DataFrame(ventas_rows),
        "detalle_venta": pd.DataFrame(det_rows),
        "producto": producto,
        "laboratorio": laboratorio,
        "sucursal": sucursal,
        "inventario": inventario,
        "evento_sucursal": evento_sucursal,
        "abastecimiento": abastecimiento,
        "promocion": promocion,
        "reporte_epidemiologico": reporte_epidemiologico,
    }


def test_cero_fuga_en_features_rezagadas_y_ma4():
    """Mutando las ventas futuras (>= t_corte) no cambia ningún rezago ni media móvil en <= t_corte."""
    datos = construir_datos_sinteticos(n_semanas=32, semilla=11)
    series = pr.construir_series_semanales(datos)
    panel = series["panel"]

    feat_original = pr.construir_features(panel, series["datos_limpios"], ventana_ma=4)

    # Corromper drásticamente las unidades a partir de la semana 18 (incluyendo t_corte)
    semanas_unicas = sorted(panel["semana"].unique())
    t_corte = semanas_unicas[18]

    panel_mutado = panel.copy()
    panel_mutado.loc[panel_mutado["semana"] >= t_corte, "unidades"] = 9999.0
    feat_mutado = pr.construir_features(panel_mutado, series["datos_limpios"], ventana_ma=4)

    cols_ventas = [
        "lag_1", "lag_2", "lag_4", "ma_4", "std_4", "ma_8",
        "media_hist_pasada", "tendencia_4", "prod_ma_4", "suc_ma_4",
    ]
    orig_hasta = feat_original[feat_original["semana"] <= t_corte].reset_index(drop=True)
    mut_hasta = feat_mutado[feat_mutado["semana"] <= t_corte].reset_index(drop=True)
    pd.testing.assert_frame_equal(orig_hasta[cols_ventas], mut_hasta[cols_ventas])

    # Comprobar aritméticamente que ma_4 de una serie usa estrictamente las 4 semanas anteriores
    s0 = feat_original[(feat_original["producto_id"] == 1) & (feat_original["sucursal_id"] == 1)].sort_values("semana")
    p0 = panel[(panel["producto_id"] == 1) & (panel["sucursal_id"] == 1)].sort_values("semana").reset_index(drop=True)
    fila_idx = 6
    sem_objetivo = p0.loc[fila_idx, "semana"]
    esperado_ma4 = p0.loc[fila_idx - 4 : fila_idx - 1, "unidades"].mean()
    obtenido_ma4 = s0.loc[s0["semana"] == sem_objetivo, "ma_4"].iloc[0]
    assert np.isclose(obtenido_ma4, esperado_ma4, atol=1e-9)

    # Verificar que StandardScaler en Pipeline solo se ajusta sobre train (sin fuga del test)
    cfg = pr.Config(horizonte_semanas=4, modelo_regresion="ridge")
    train, test, _ = pr.dividir_temporal(feat_original, cfg)
    eval_res = pr.evaluar_modelos(train, test, cfg)
    scaler = eval_res["modelos_validacion"]["ridge"].named_steps["prep"].named_transformers_["num"]
    np.testing.assert_allclose(
        scaler.mean_,
        train[pr.FEATURES_NUMERICAS].to_numpy(dtype=float).mean(axis=0),
        atol=1e-6,
    )


def test_deteccion_y_explicacion_cuatro_tipos_quiebre():
    """Detecta y explica automáticamente los 4 tipos de quiebres mediante joins multi-tabla."""
    datos = construir_datos_sinteticos(n_semanas=36, semilla=7, con_quiebres=True)
    cfg = pr.Config(horizonte_semanas=4)
    series = pr.construir_series_semanales(datos, cfg)
    quiebres = pr.detectar_y_explicar_quiebres(series, cfg)

    tipos = set(quiebres["tipo_quiebre"].unique())
    assert tipos == {
        "brote_epidemiologico",
        "desabasto_laboratorio",
        "promocion",
        "cambio_sucursal",
    }

    # Cada quiebre debe incluir causa, periodo válido, efecto en unidades/Q y >= 2 tablas de contexto
    for _, row in quiebres.iterrows():
        assert isinstance(row["causa"], str) and len(row["causa"]) > 15
        assert pd.Timestamp(row["fecha_inicio"]) <= pd.Timestamp(row["fecha_fin"])
        assert np.isfinite(row["efecto_unidades"])
        assert np.isfinite(row["efecto_dinero_q"])
        tablas = [t.strip() for t in row["tablas_join"].split(",")]
        assert "venta" in tablas and len(tablas) >= 3

    # Verificar signos coherentes del impacto cuantificado
    promo = quiebres[quiebres["tipo_quiebre"] == "promocion"].iloc[0]
    assert promo["efecto_unidades"] > 0 and promo["efecto_dinero_q"] > 0

    brote = quiebres[quiebres["tipo_quiebre"] == "brote_epidemiologico"].iloc[0]
    assert brote["efecto_unidades"] > 0 and brote["efecto_dinero_q"] > 0

    cierre = quiebres[quiebres["tipo_quiebre"] == "cambio_sucursal"].iloc[0]
    assert cierre["efecto_unidades"] < 0 and cierre["efecto_dinero_q"] < 0

    desab_caida = quiebres[
        (quiebres["tipo_quiebre"] == "desabasto_laboratorio") & (quiebres["direccion"] == "caida")
    ]
    assert len(desab_caida) >= 1
    assert desab_caida.iloc[0]["efecto_unidades"] < 0 and desab_caida.iloc[0]["efecto_dinero_q"] < 0


def test_validacion_temporal_estricta_y_metricas():
    """Valida separación temporal estricta (train < test) y cálculo exacto de MAE y RMSE."""
    datos = construir_datos_sinteticos(n_semanas=30, semilla=19)
    cfg = pr.Config(horizonte_semanas=4, modelo_regresion="auto")
    r = pr.ejecutar(datos, cfg)

    assert r["train"]["semana"].max() < r["test"]["semana"].min()
    assert r["test"]["semana"].nunique() == 4

    tabla = r["evaluacion"]["tabla_comparativa"]
    modelos_presentes = set(tabla["modelo"])
    assert {"ridge", "random_forest", "gradient_boosting", "linea_base_semana_anterior", "linea_base_ma4"}.issubset(
        modelos_presentes
    )

    y_real = r["test"]["unidades"].to_numpy(dtype=float)
    for nombre in pr.MODELOS:
        pred = r["evaluacion"]["predicciones_test"][nombre]
        assert (pred >= 0.0).all()
        fila = tabla[tabla["modelo"] == nombre].iloc[0]
        assert np.isclose(fila["mae"], mean_absolute_error(y_real, pred), atol=1e-4)
        assert np.isclose(fila["rmse"], root_mean_squared_error(y_real, pred), atol=1e-4)

    # En modo auto, el modelo elegido debe ser el de menor MAE entre los modelos de regresión
    solo_reg = tabla[tabla["tipo"] == "regresion"]
    mejor_mae = solo_reg["mae"].min()
    mae_elegido = solo_reg.loc[solo_reg["modelo"] == r["resumen"]["modelo_elegido"], "mae"].iloc[0]
    assert np.isclose(mae_elegido, mejor_mae, atol=1e-6)


@pytest.mark.parametrize("modelo", pr.MODELOS)
def test_seleccion_modelo_regresion_por_parametro(modelo):
    """Permite elegir explícitamente ridge, random_forest o gradient_boosting por parámetro."""
    datos = construir_datos_sinteticos(n_semanas=30, semilla=5)
    r = pr.ejecutar(datos, pr.Config(horizonte_semanas=4, modelo_regresion=modelo))
    assert r["resumen"]["modelo_elegido"] == modelo


def test_modelo_invalido_lanza_error():
    with pytest.raises(ValueError):
        pr.Config(modelo_regresion="modelo_inexistente").validar()


def test_tabla_compras_no_negativa_y_decisiones_negocio(tmp_path):
    """Tabla de compras nunca tiene cantidades negativas y siempre se generan >= 3 decisiones."""
    datos = construir_datos_sinteticos(n_semanas=36, semilla=7, con_quiebres=True)
    cfg = pr.Config(horizonte_semanas=4, modelo_regresion="ridge", salida_dir=str(tmp_path))
    r = pr.ejecutar(datos, cfg)

    compras = r["tabla_compras"]
    assert len(compras) == 12  # 4 productos x 3 sucursales
    assert (compras["cantidad_a_pedir"] >= 0).all()
    assert (compras["stock_seguridad"] >= 0).all()
    assert (compras["costo_pedido_q"] >= 0).all()
    # Debe existir al menos un producto con pedido > 0 (stock bajo) y otro en 0 (stock alto)
    assert (compras["cantidad_a_pedir"] > 0).any()
    assert (compras["cantidad_a_pedir"] == 0).any()

    # Pronóstico cubre exactamente 4 semanas futuras posteriores a la última semana histórica
    assert r["pronostico"]["semana"].nunique() == 4
    assert r["pronostico"]["semana"].min() > r["series"]["panel"]["semana"].max()

    # Al menos 3 decisiones concretas
    assert len(r["decisiones"]) >= 3
    for d in r["decisiones"]:
        assert d["decision"] and d["justificacion"] and d["tipo"] and d["quiebre_origen"]

    # Archivos exportados en salida_dir
    assert (tmp_path / "resumen_pronostico.json").exists()
    assert (tmp_path / "tabla_compras.csv").exists()
    assert (tmp_path / "pronostico_semanal.csv").exists()
    resumen_json = json.loads((tmp_path / "resumen_pronostico.json").read_text(encoding="utf-8"))
    assert resumen_json["resumen"]["modelo_elegido"] == "ridge"

    # Incluso sin quiebres, el motor debe generar >= 3 decisiones dinámicas
    datos_sin_q = construir_datos_sinteticos(n_semanas=24, semilla=3, con_quiebres=False)
    r_sin_q = pr.ejecutar(datos_sin_q, pr.Config(horizonte_semanas=4, modelo_regresion="ridge"))
    assert len(r_sin_q["decisiones"]) >= 3
