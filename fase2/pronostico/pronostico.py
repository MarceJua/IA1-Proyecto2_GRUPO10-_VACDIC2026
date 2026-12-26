"""Módulo 10 · Análisis de quiebres, pronóstico de demanda y decisiones de BI.

Uso por CLI:
    DB_URL=postgresql+psycopg://usuario:clave@host:puerto/farmacia python -m fase2.pronostico.pronostico

Todos los parámetros son configurables mediante variables de entorno o `Config`
(cero fechas, productos, laboratorios ni sucursales quemados en el código).
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

SEMILLA = 42
MODELOS = ("ridge", "random_forest", "gradient_boosting")

FEATURES_NUMERICAS = [
    "lag_1",
    "lag_2",
    "lag_4",
    "ma_4",
    "std_4",
    "ma_8",
    "media_hist_pasada",
    "tendencia_4",
    "prod_ma_4",
    "suc_ma_4",
    "semana_sin",
    "semana_cos",
    "promo_activa",
    "promo_descuento_pct",
    "casos_ira",
    "casos_ira_lag1",
    "casos_ira_rel",
    "stock_disponible",
    "existencias_previas",
    "desabasto_activo",
    "sustituto_sin_stock",
    "sucursal_cerrada",
    "evento_sucursal_activo",
    "precio_venta",
    "es_generico",
    "requiere_receta",
]

FEATURES_CATEGORICAS = [
    "categoria",
    "region",
    "sucursal_id_cat",
    "producto_id_cat",
]

TODAS_LAS_FEATURES = FEATURES_NUMERICAS + FEATURES_CATEGORICAS


@dataclass
class Config:
    """Parámetros del pipeline de análisis de quiebres y pronóstico."""

    fecha_corte: str = ""                 # vacío = últimas `horizonte_semanas` completas
    horizonte_semanas: int = 4
    modelo_regresion: str = "auto"        # auto | ridge | random_forest | gradient_boosting
    ventana_ma: int = 4
    z_umbral_quiebre: float = 2.0
    pct_umbral_quiebre: float = 0.35
    factor_stock_seguridad: float = 1.5
    min_pct_stock_seguridad: float = 0.20
    salida_dir: str = ""                  # opcional: carpeta donde guardar JSON/CSV

    @classmethod
    def desde_entorno(cls) -> "Config":
        cfg = cls()
        env = os.environ
        mapa = [
            ("fecha_corte", "FECHA_CORTE", str),
            ("horizonte_semanas", "HORIZONTE_SEMANAS", int),
            ("modelo_regresion", "MODELO_REGRESION", str),
            ("ventana_ma", "VENTANA_MA", int),
            ("z_umbral_quiebre", "Z_UMBRAL_QUIEBRE", float),
            ("pct_umbral_quiebre", "PCT_UMBRAL_QUIEBRE", float),
            ("factor_stock_seguridad", "FACTOR_STOCK_SEGURIDAD", float),
            ("min_pct_stock_seguridad", "MIN_PCT_STOCK_SEGURIDAD", float),
            ("salida_dir", "SALIDA_DIR", str),
        ]
        for attr, key, tipo in mapa:
            val = env.get(key)
            if val is not None and str(val).strip() != "":
                setattr(cfg, attr, tipo(val))
        cfg.validar()
        return cfg

    def validar(self) -> None:
        if self.modelo_regresion not in ("auto", *MODELOS):
            raise ValueError(
                f"MODELO_REGRESION debe ser 'auto' o uno de {MODELOS}; "
                f"recibido: {self.modelo_regresion!r}"
            )
        if self.horizonte_semanas < 1:
            raise ValueError("HORIZONTE_SEMANAS debe ser >= 1")
        if self.ventana_ma < 2:
            raise ValueError("VENTANA_MA debe ser >= 2")
        if self.z_umbral_quiebre <= 0:
            raise ValueError("Z_UMBRAL_QUIEBRE debe ser > 0")
        if self.pct_umbral_quiebre <= 0:
            raise ValueError("PCT_UMBRAL_QUIEBRE debe ser > 0")


# ---------------------------------------------------------------------------
# 1. Extracción y limpieza
# ---------------------------------------------------------------------------

def cargar_datos(db_url: str) -> dict[str, pd.DataFrame]:
    """Extrae las 10 tablas requeridas del esquema `farmacia` en PostgreSQL."""
    import sqlalchemy as sa

    motor = sa.create_engine(db_url)
    consultas = {
        "venta": (
            "SELECT venta_id, fecha, sucursal_id, cliente_id, total "
            "FROM farmacia.venta"
        ),
        "detalle_venta": (
            "SELECT detalle_id, venta_id, producto_id, cantidad, precio_unitario, descuento "
            "FROM farmacia.detalle_venta"
        ),
        "producto": (
            "SELECT producto_id, nombre, principio_activo, laboratorio_id, presentacion, "
            "categoria, precio_venta, costo, requiere_receta "
            "FROM farmacia.producto"
        ),
        "laboratorio": (
            "SELECT laboratorio_id, nombre, tipo "
            "FROM farmacia.laboratorio"
        ),
        "sucursal": (
            "SELECT sucursal_id, nombre, region, fecha_apertura, estado "
            "FROM farmacia.sucursal"
        ),
        "inventario": (
            "SELECT inventario_id, producto_id, sucursal_id, fecha, existencias "
            "FROM farmacia.inventario"
        ),
        "evento_sucursal": (
            "SELECT evento_id, sucursal_id, tipo, fecha_inicio, fecha_fin, descripcion "
            "FROM farmacia.evento_sucursal"
        ),
        "abastecimiento": (
            "SELECT abastecimiento_id, laboratorio_id, producto_id, sucursal_id, "
            "fecha_pedido, fecha_entrega, cantidad_pedida, cantidad_entregada, estado "
            "FROM farmacia.abastecimiento"
        ),
        "promocion": (
            "SELECT promocion_id, nombre, producto_id, categoria, sucursal_id, "
            "fecha_inicio, fecha_fin, descuento_pct "
            "FROM farmacia.promocion"
        ),
        "reporte_epidemiologico": (
            "SELECT reporte_id, region, semana_inicio, casos_ira "
            "FROM farmacia.reporte_epidemiologico"
        ),
    }
    with motor.connect() as con:
        return {k: pd.read_sql(sa.text(q), con) for k, q in consultas.items()}


def _a_datetime_ns(valores: pd.Series) -> pd.Series:
    """Normaliza una serie de fechas a `datetime64[ns]` (compatible con pandas 2.x y 3.x)."""
    return pd.to_datetime(valores).astype("datetime64[ns]")


def inicio_semana(fechas: pd.Series) -> pd.Series:
    """Devuelve el lunes 00:00:00 de la semana ISO correspondiente a cada fecha."""
    dt = _a_datetime_ns(fechas).dt.normalize()
    return (dt - pd.to_timedelta(dt.dt.day_of_week, unit="D")).astype("datetime64[ns]")


def _normalizar_tablas(datos: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Limpia tipos de fecha y numéricos sin mutar los DataFrames originales."""
    d = {k: v.copy() for k, v in datos.items()}

    d["venta"]["fecha"] = _a_datetime_ns(d["venta"]["fecha"])
    d["venta"]["sucursal_id"] = d["venta"]["sucursal_id"].astype(int)
    d["venta"]["total"] = pd.to_numeric(d["venta"]["total"], errors="coerce").fillna(0.0)

    dv = d["detalle_venta"]
    dv["venta_id"] = dv["venta_id"].astype(int)
    dv["producto_id"] = dv["producto_id"].astype(int)
    dv["cantidad"] = pd.to_numeric(dv["cantidad"], errors="coerce")
    dv["precio_unitario"] = pd.to_numeric(dv["precio_unitario"], errors="coerce")
    dv["descuento"] = pd.to_numeric(dv["descuento"], errors="coerce").fillna(0.0).clip(0.0, 100.0)
    d["detalle_venta"] = dv.dropna(subset=["cantidad", "precio_unitario"])
    d["detalle_venta"] = d["detalle_venta"][
        (d["detalle_venta"]["cantidad"] > 0) & (d["detalle_venta"]["precio_unitario"] > 0)
    ].copy()

    p = d["producto"]
    p["producto_id"] = p["producto_id"].astype(int)
    p["laboratorio_id"] = p["laboratorio_id"].astype(int)
    p["precio_venta"] = pd.to_numeric(p["precio_venta"], errors="coerce").astype(float)
    p["costo"] = pd.to_numeric(p["costo"], errors="coerce").astype(float)
    p["requiere_receta"] = p["requiere_receta"].astype(bool)

    d["laboratorio"]["laboratorio_id"] = d["laboratorio"]["laboratorio_id"].astype(int)

    s = d["sucursal"]
    s["sucursal_id"] = s["sucursal_id"].astype(int)
    s["fecha_apertura"] = _a_datetime_ns(s["fecha_apertura"]).dt.normalize()

    if len(d["inventario"]):
        inv = d["inventario"]
        inv["producto_id"] = inv["producto_id"].astype(int)
        inv["sucursal_id"] = inv["sucursal_id"].astype(int)
        inv["fecha"] = _a_datetime_ns(inv["fecha"]).dt.normalize()
        inv["existencias"] = pd.to_numeric(inv["existencias"], errors="coerce").fillna(0).clip(lower=0)

    if len(d["evento_sucursal"]):
        ev = d["evento_sucursal"]
        ev["sucursal_id"] = ev["sucursal_id"].astype(int)
        ev["fecha_inicio"] = _a_datetime_ns(ev["fecha_inicio"]).dt.normalize()
        ev["fecha_fin"] = _a_datetime_ns(ev["fecha_fin"]).dt.normalize()

    if len(d["abastecimiento"]):
        ab = d["abastecimiento"]
        ab["laboratorio_id"] = ab["laboratorio_id"].astype(int)
        ab["producto_id"] = ab["producto_id"].astype(int)
        ab["sucursal_id"] = ab["sucursal_id"].astype(int)
        ab["fecha_pedido"] = _a_datetime_ns(ab["fecha_pedido"]).dt.normalize()
        ab["fecha_entrega"] = _a_datetime_ns(ab["fecha_entrega"]).dt.normalize()
        ab["cantidad_pedida"] = pd.to_numeric(ab["cantidad_pedida"], errors="coerce").fillna(0)
        ab["cantidad_entregada"] = pd.to_numeric(ab["cantidad_entregada"], errors="coerce").fillna(0)

    if len(d["promocion"]):
        pr = d["promocion"]
        pr["fecha_inicio"] = _a_datetime_ns(pr["fecha_inicio"]).dt.normalize()
        pr["fecha_fin"] = _a_datetime_ns(pr["fecha_fin"]).dt.normalize()
        pr["descuento_pct"] = pd.to_numeric(pr["descuento_pct"], errors="coerce").fillna(0.0)

    if len(d["reporte_epidemiologico"]):
        re = d["reporte_epidemiologico"]
        re["semana_inicio"] = inicio_semana(re["semana_inicio"])
        re["casos_ira"] = pd.to_numeric(re["casos_ira"], errors="coerce").fillna(0.0)

    return d


def preparar_lineas(datos: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Une detalle_venta, venta, producto, laboratorio y sucursal a nivel de línea."""
    d = _normalizar_tablas(datos)
    prod = d["producto"].rename(columns={"nombre": "producto_nombre"})
    lab = d["laboratorio"].rename(columns={"nombre": "laboratorio_nombre", "tipo": "laboratorio_tipo"})
    suc = d["sucursal"].rename(columns={"nombre": "sucursal_nombre"})

    lineas = (
        d["detalle_venta"]
        .merge(d["venta"][["venta_id", "fecha", "sucursal_id"]], on="venta_id", how="inner")
        .merge(prod, on="producto_id", how="inner")
        .merge(lab, on="laboratorio_id", how="inner")
        .merge(suc[["sucursal_id", "sucursal_nombre", "region", "fecha_apertura"]], on="sucursal_id", how="inner")
    )
    lineas["precio_neto"] = lineas["precio_unitario"] * (1.0 - lineas["descuento"] / 100.0)
    lineas["ingresos"] = lineas["cantidad"] * lineas["precio_neto"]
    lineas["margen"] = lineas["cantidad"] * (lineas["precio_neto"] - lineas["costo"])
    lineas["semana"] = inicio_semana(lineas["fecha"])
    return lineas


def construir_series_semanales(
    datos: dict[str, pd.DataFrame],
    cfg: Config | None = None,
) -> dict[str, Any]:
    """Construye el panel semanal completo `(producto_id, sucursal_id, semana)` y agregados."""
    cfg = cfg or Config()
    d = _normalizar_tablas(datos)
    lineas = preparar_lineas(d)
    if lineas.empty:
        raise ValueError("No hay ventas válidas en la base de datos.")

    min_fecha = lineas["fecha"].min().normalize()
    max_fecha = lineas["fecha"].max().normalize()
    todas_semanas = pd.date_range(
        inicio_semana(pd.Series([min_fecha])).iloc[0],
        inicio_semana(pd.Series([max_fecha])).iloc[0],
        freq="W-MON",
        unit="ns",
    )
    # Descarta semanas de frontera incompletas (< 7 días cubiertos) si hay suficiente historia
    semanas_completas = [
        s for s in todas_semanas if s >= min_fecha and (s + pd.Timedelta(days=6)) <= max_fecha
    ]
    if len(semanas_completas) >= cfg.horizonte_semanas + max(cfg.ventana_ma + 4, 8):
        semanas = pd.DatetimeIndex(semanas_completas).astype("datetime64[ns]")
        lineas = lineas[lineas["semana"].isin(semanas)].copy()
    else:
        semanas = todas_semanas.astype("datetime64[ns]")

    agg_ps = (
        lineas.groupby(["producto_id", "sucursal_id", "semana"], as_index=False)
        .agg(
            unidades=("cantidad", "sum"),
            ingresos=("ingresos", "sum"),
            margen=("margen", "sum"),
            num_ventas=("venta_id", "nunique"),
            descuento_promedio=("descuento", "mean"),
        )
    )

    prod_meta = (
        d["producto"]
        .rename(columns={"nombre": "producto_nombre"})
        .merge(
            d["laboratorio"].rename(
                columns={"nombre": "laboratorio_nombre", "tipo": "laboratorio_tipo"}
            ),
            on="laboratorio_id",
            how="left",
        )
    )
    suc_meta = d["sucursal"].rename(columns={"nombre": "sucursal_nombre"})

    # Panel cartesiano completo (producto x sucursal x semana) respetando fecha_apertura
    grid = pd.MultiIndex.from_product(
        [prod_meta["producto_id"].unique(), suc_meta["sucursal_id"].unique(), semanas],
        names=["producto_id", "sucursal_id", "semana"],
    ).to_frame(index=False)
    grid = grid.merge(suc_meta, on="sucursal_id", how="left")
    grid["semana_apertura"] = inicio_semana(grid["fecha_apertura"])
    grid = grid[grid["semana"] >= grid["semana_apertura"]].drop(columns=["semana_apertura"])
    grid = grid.merge(prod_meta, on="producto_id", how="left")

    panel = grid.merge(agg_ps, on=["producto_id", "sucursal_id", "semana"], how="left")
    for col in ("unidades", "ingresos", "margen", "descuento_promedio"):
        panel[col] = panel[col].fillna(0.0).astype(float)
    panel["num_ventas"] = panel["num_ventas"].fillna(0).astype(int)
    panel = panel.sort_values(["producto_id", "sucursal_id", "semana"]).reset_index(drop=True)

    # Series agregadas
    serie_categoria_region = (
        panel.groupby(["categoria", "region", "semana"], as_index=False)
        .agg(unidades=("unidades", "sum"), ingresos=("ingresos", "sum"), margen=("margen", "sum"))
        .sort_values(["categoria", "region", "semana"])
        .reset_index(drop=True)
    )
    serie_producto = (
        panel.groupby(
            [
                "producto_id",
                "producto_nombre",
                "principio_activo",
                "categoria",
                "laboratorio_id",
                "laboratorio_nombre",
                "laboratorio_tipo",
                "semana",
            ],
            as_index=False,
        )
        .agg(unidades=("unidades", "sum"), ingresos=("ingresos", "sum"), margen=("margen", "sum"))
        .sort_values(["producto_id", "semana"])
        .reset_index(drop=True)
    )
    serie_sucursal = (
        panel.groupby(["sucursal_id", "sucursal_nombre", "region", "semana"], as_index=False)
        .agg(unidades=("unidades", "sum"), ingresos=("ingresos", "sum"), margen=("margen", "sum"))
        .sort_values(["sucursal_id", "semana"])
        .reset_index(drop=True)
    )
    serie_total = (
        panel.groupby("semana", as_index=False)
        .agg(unidades=("unidades", "sum"), ingresos=("ingresos", "sum"), margen=("margen", "sum"))
        .sort_values("semana")
        .reset_index(drop=True)
    )

    return {
        "datos_limpios": d,
        "lineas": lineas,
        "semanas": semanas,
        "panel": panel,
        "serie_categoria_region": serie_categoria_region,
        "serie_producto": serie_producto,
        "serie_sucursal": serie_sucursal,
        "serie_total": serie_total,
    }


# ---------------------------------------------------------------------------
# 2. Detección y explicación de quiebres (Criterio 3.2)
# ---------------------------------------------------------------------------

def detectar_quiebres_serie(
    df_serie: pd.DataFrame,
    ventana_ma: int = 4,
    z_umbral: float = 2.0,
    pct_umbral: float = 0.35,
) -> list[dict[str, Any]]:
    """Detecta episodios de quiebre (alza o caída) en una serie semanal sin fuga de datos.

    Compara cada semana contra la media móvil pasada de `ventana_ma` semanas (`shift(1)`).
    Al abrir un episodio, congela la línea base previa al quiebre para capturar la duración
    completa de eventos sostenidos (brotes, desabastos, remodelaciones o promociones).
    """
    s = df_serie.sort_values("semana").reset_index(drop=True)
    if len(s) <= ventana_ma + 1:
        return []

    u = s["unidades"].to_numpy(dtype=float)
    q = s["ingresos"].to_numpy(dtype=float)
    semanas = pd.to_datetime(s["semana"]).to_numpy()

    ma_u = s["unidades"].shift(1).rolling(ventana_ma, min_periods=2).mean().to_numpy(dtype=float)
    ma_q = s["ingresos"].shift(1).rolling(ventana_ma, min_periods=2).mean().to_numpy(dtype=float)
    std_corta = s["unidades"].shift(1).rolling(ventana_ma, min_periods=2).std().fillna(0.0).to_numpy(dtype=float)
    std_larga = s["unidades"].shift(1).rolling(12, min_periods=4).std().fillna(0.0).to_numpy(dtype=float)
    # Piso de varianza Poisson sqrt(ma) evita falsos positivos en series de muy bajo volumen
    std_ref = np.maximum.reduce([std_corta, std_larga, np.sqrt(np.maximum(np.nan_to_num(ma_u), 1.0)), np.ones(len(s))])

    episodios: list[dict[str, Any]] = []
    activo: dict[str, Any] | None = None

    def cerrar_episodio(ep: dict[str, Any]) -> None:
        idxs = ep["indices"]
        obs_u = float(u[idxs].sum())
        esp_u = float(ep["ref_u"] * len(idxs))
        obs_q = float(q[idxs].sum())
        esp_q = float(ep["ref_q"] * len(idxs))
        efecto_u = obs_u - esp_u
        efecto_q = obs_q - esp_q
        cambio_pct = (efecto_u / esp_u * 100.0) if esp_u > 0 else 0.0
        sem_ini = pd.Timestamp(semanas[idxs[0]])
        sem_fin = pd.Timestamp(semanas[idxs[-1]])
        episodios.append({
            "semana_inicio": sem_ini,
            "semana_fin": sem_fin,
            "fecha_inicio": sem_ini.date().isoformat(),
            "fecha_fin": (sem_fin + pd.Timedelta(days=6)).date().isoformat(),
            "semanas_duracion": len(idxs),
            "direccion": ep["direccion"],
            "unidades_observadas": round(obs_u, 2),
            "unidades_esperadas": round(esp_u, 2),
            "efecto_unidades": round(efecto_u, 2),
            "cambio_pct": round(cambio_pct, 2),
            "ingresos_observados_q": round(obs_q, 2),
            "ingresos_esperados_q": round(esp_q, 2),
            "efecto_dinero_q": round(efecto_q, 2),
            "z_score_pico": round(float(ep["z_pico"]), 2),
        })

    for t in range(ventana_ma, len(s)):
        if np.isnan(ma_u[t]) or ma_u[t] < 1.0:
            if activo is not None:
                cerrar_episodio(activo)
                activo = None
            continue

        if activo is None:
            z = (u[t] - ma_u[t]) / std_ref[t]
            pct = (u[t] - ma_u[t]) / max(ma_u[t], 1e-6)
            disparo_general = abs(z) >= z_umbral and abs(pct) >= pct_umbral
            # Caída total a cero (quiebre de stock o cierre) con actividad previa sostenida
            disparo_cero = u[t] == 0.0 and ma_u[t] >= 2.5
            if disparo_general or disparo_cero:
                activo = {
                    "indices": [t],
                    "ref_u": float(ma_u[t]),
                    "ref_q": float(ma_q[t]),
                    "ref_std": float(std_ref[t]),
                    "direccion": "alza" if u[t] > ma_u[t] else "caida",
                    "z_pico": float(z),
                }
        else:
            ref_u = activo["ref_u"]
            ref_std = activo["ref_std"]

            def _en_quiebre(idx: int) -> tuple[bool, float]:
                z_r = (u[idx] - ref_u) / ref_std
                p_r = (u[idx] - ref_u) / max(ref_u, 1e-6)
                if activo["direccion"] == "alza":
                    ok = (z_r >= 0.65 * z_umbral) and (p_r >= 0.65 * pct_umbral)
                else:
                    ok = (
                        (z_r <= -0.65 * z_umbral and p_r <= -0.65 * pct_umbral)
                        or (u[idx] == 0.0 and ref_u >= 2.0)
                    )
                return ok, float(z_r)

            continua, z_rel = _en_quiebre(t)
            # Tolerancia de 1 semana puente para ruido Poisson en episodios sostenidos
            if not continua and (t + 1) < len(s):
                sig_ok, _ = _en_quiebre(t + 1)
                sin_reversion = (
                    (u[t] >= ref_u * 0.85) if activo["direccion"] == "alza" else (u[t] <= ref_u * 1.15)
                )
                if sig_ok and sin_reversion:
                    continua = True

            if continua:
                activo["indices"].append(t)
                if abs(z_rel) > abs(activo["z_pico"]):
                    activo["z_pico"] = float(z_rel)
            else:
                cerrar_episodio(activo)
                activo = None
                z = (u[t] - ma_u[t]) / std_ref[t]
                pct = (u[t] - ma_u[t]) / max(ma_u[t], 1e-6)
                if (abs(z) >= z_umbral and abs(pct) >= pct_umbral) or (u[t] == 0.0 and ma_u[t] >= 2.5):
                    activo = {
                        "indices": [t],
                        "ref_u": float(ma_u[t]),
                        "ref_q": float(ma_q[t]),
                        "ref_std": float(std_ref[t]),
                        "direccion": "alza" if u[t] > ma_u[t] else "caida",
                        "z_pico": float(z),
                    }

    if activo is not None:
        cerrar_episodio(activo)

    return episodios


def _rangos_se_traslapan(ini1: pd.Timestamp, fin1: pd.Timestamp, ini2: pd.Timestamp, fin2: pd.Timestamp) -> bool:
    return (ini1 <= fin2) and (fin1 >= ini2)


def _explicar_episodio(
    ep: dict[str, Any],
    contexto: dict[str, Any],
    datos: dict[str, pd.DataFrame],
    ira_stats: pd.DataFrame,
) -> dict[str, Any]:
    """Asocia un episodio de quiebre con su causa mediante joins con >= 2 tablas de contexto."""
    f_ini = pd.Timestamp(ep["fecha_inicio"])
    f_fin = pd.Timestamp(ep["fecha_fin"])
    max_fecha_bd = datos["venta"]["fecha"].max().normalize()

    nivel = contexto["nivel"]
    direccion = ep["direccion"]

    candidatos: list[tuple[int, dict[str, Any]]] = []

    # 1) Cambio en sucursal: venta + sucursal + evento_sucursal
    if len(datos["evento_sucursal"]):
        ev_join = datos["evento_sucursal"].merge(
            datos["sucursal"][["sucursal_id", "nombre", "region"]],
            on="sucursal_id",
            how="inner",
        )
        if nivel == "sucursal":
            ev_sub = ev_join[ev_join["sucursal_id"] == contexto["sucursal_id"]]
        elif nivel == "categoria_region":
            ev_sub = ev_join[ev_join["region"] == contexto["region"]]
        else:
            ev_sub = pd.DataFrame()

        matches_ev = []
        for _, row in ev_sub.iterrows():
            ev_fin = row["fecha_fin"] if pd.notna(row["fecha_fin"]) else max_fecha_bd
            if _rangos_se_traslapan(f_ini, f_fin, row["fecha_inicio"], ev_fin):
                matches_ev.append(row)
        if matches_ev:
            r0 = matches_ev[0]
            prio = 100 if nivel == "sucursal" else 40
            desc = r0["descripcion"] or r0["tipo"]
            candidatos.append((
                prio,
                {
                    "tipo_quiebre": "cambio_sucursal",
                    "causa": (
                        f"Evento de sucursal ({r0['tipo']}) en {r0['nombre']}: {desc} "
                        f"({r0['fecha_inicio'].date()} a "
                        f"{(r0['fecha_fin'].date() if pd.notna(r0['fecha_fin']) else 'vigente')})."
                    ),
                    "tablas_join": ["venta", "sucursal", "evento_sucursal"],
                    "evento_ref": f"evento_id={int(r0['evento_id'])}",
                },
            ))

    # 2) Promoción: venta + producto + promocion (+ sucursal)
    if len(datos["promocion"]):
        pr = datos["promocion"].merge(
            datos["producto"][["producto_id", "nombre", "categoria"]],
            on="producto_id",
            how="left",
            suffixes=("", "_prod"),
        )
        matches_pr = []
        for _, row in pr.iterrows():
            if not _rangos_se_traslapan(f_ini, f_fin, row["fecha_inicio"], row["fecha_fin"]):
                continue
            if nivel == "producto":
                aplica_prod = pd.notna(row["producto_id"]) and int(row["producto_id"]) == contexto["producto_id"]
                aplica_cat = pd.isna(row["producto_id"]) and row["categoria"] == contexto["categoria"]
                if aplica_prod or aplica_cat:
                    matches_pr.append(row)
            elif nivel == "categoria_region":
                aplica_cat = (
                    row["categoria"] == contexto["categoria"]
                    or row.get("categoria_prod") == contexto["categoria"]
                )
                if aplica_cat:
                    matches_pr.append(row)
        if matches_pr and direccion == "alza":
            r0 = matches_pr[0]
            prio = 95 if nivel == "producto" else 45
            candidatos.append((
                prio,
                {
                    "tipo_quiebre": "promocion",
                    "causa": (
                        f"Promoción '{r0['nombre']}' con {float(r0['descuento_pct']):.0f}% de descuento "
                        f"({r0['fecha_inicio'].date()} a {r0['fecha_fin'].date()})."
                    ),
                    "tablas_join": ["venta", "producto", "promocion"],
                    "evento_ref": f"promocion_id={int(r0['promocion_id'])}",
                },
            ))

    # 3) Desabasto de laboratorio: venta + producto + laboratorio + abastecimiento + inventario
    if nivel == "producto":
        pid = contexto["producto_id"]
        pa = contexto["principio_activo"]
        ab_join = datos["abastecimiento"].merge(
            datos["producto"][["producto_id", "nombre", "principio_activo"]],
            on="producto_id",
            how="inner",
        ).merge(
            datos["laboratorio"][["laboratorio_id", "nombre", "tipo"]],
            on="laboratorio_id",
            how="inner",
            suffixes=("_prod", "_lab"),
        )
        inv_join = datos["inventario"].merge(
            datos["producto"][["producto_id", "nombre", "principio_activo", "laboratorio_id"]],
            on="producto_id",
            how="inner",
        ).merge(
            datos["laboratorio"][["laboratorio_id", "nombre", "tipo"]],
            on="laboratorio_id",
            how="inner",
            suffixes=("_prod", "_lab"),
        )

        ventana_ini_ab = f_ini - pd.Timedelta(days=21)
        ventana_fin_ab = f_fin + pd.Timedelta(days=14)
        ab_fallos = ab_join[
            (ab_join["estado"].isin(["no_surtido", "parcial"]))
            & (ab_join["fecha_pedido"] >= ventana_ini_ab)
            & (ab_join["fecha_pedido"] <= ventana_fin_ab)
        ]
        inv_cero = inv_join[
            (inv_join["existencias"] == 0)
            & (inv_join["fecha"] >= f_ini - pd.Timedelta(days=7))
            & (inv_join["fecha"] <= f_fin + pd.Timedelta(days=7))
        ]

        if direccion == "caida":
            ab_propio = ab_fallos[ab_fallos["producto_id"] == pid]
            inv_propio = inv_cero[inv_cero["producto_id"] == pid]
            if len(ab_propio) or len(inv_propio):
                lab_nombre = (
                    ab_propio["nombre_lab"].iloc[0]
                    if len(ab_propio)
                    else inv_propio["nombre_lab"].iloc[0]
                )
                n_fallos = len(ab_propio)
                n_cero = len(inv_propio)
                candidatos.append((
                    98,
                    {
                        "tipo_quiebre": "desabasto_laboratorio",
                        "causa": (
                            f"Desabasto del laboratorio {lab_nombre}: {n_fallos} pedidos no surtidos/parciales "
                            f"y {n_cero} registros de inventario en 0 unidades durante el periodo."
                        ),
                        "tablas_join": ["venta", "producto", "laboratorio", "abastecimiento", "inventario"],
                        "evento_ref": f"desabasto_producto_{pid}",
                    },
                ))
        elif direccion == "alza":
            # Efecto sustitución: otro producto con el mismo principio activo en desabasto
            ab_equiv = ab_fallos[(ab_fallos["principio_activo"] == pa) & (ab_fallos["producto_id"] != pid)]
            inv_equiv = inv_cero[(inv_cero["principio_activo"] == pa) & (inv_cero["producto_id"] != pid)]
            if len(ab_equiv) or len(inv_equiv):
                ref_df = ab_equiv if len(ab_equiv) else inv_equiv
                prod_desab = ref_df["nombre_prod"].iloc[0]
                lab_desab = ref_df["nombre_lab"].iloc[0]
                candidatos.append((
                    90,
                    {
                        "tipo_quiebre": "desabasto_laboratorio",
                        "causa": (
                            f"Efecto sustitución por desabasto de {prod_desab} ({lab_desab}, "
                            f"mismo principio activo '{pa}'): la demanda migró al equivalente disponible."
                        ),
                        "tablas_join": ["venta", "producto", "laboratorio", "abastecimiento", "inventario"],
                        "evento_ref": f"sustitucion_{pa}",
                    },
                ))

    # 4) Brote epidemiológico: venta + sucursal.region + reporte_epidemiologico
    if len(datos["reporte_epidemiologico"]) and direccion == "alza":
        regiones_eval = []
        if nivel in ("categoria_region", "sucursal"):
            regiones_eval = [contexto["region"]]
        elif nivel == "producto":
            # Revisar si alguna región tuvo brote elevado en este periodo
            regiones_eval = sorted(datos["reporte_epidemiologico"]["region"].unique().tolist())

        mejor_brote = None
        for reg in regiones_eval:
            re_sub = datos["reporte_epidemiologico"][
                (datos["reporte_epidemiologico"]["region"] == reg)
                & (datos["reporte_epidemiologico"]["semana_inicio"] >= ep["semana_inicio"])
                & (datos["reporte_epidemiologico"]["semana_inicio"] <= ep["semana_fin"])
            ]
            if re_sub.empty:
                continue
            stats_reg = ira_stats.loc[reg]
            pico_ira = float(re_sub["casos_ira"].max())
            prom_ira = float(re_sub["casos_ira"].mean())
            base_ira = float(stats_reg["mediana"])
            mad_ira = max(float(stats_reg["mad"]), 1.0)
            z_robusto = (prom_ira - base_ira) / (1.4826 * mad_ira)
            ratio = prom_ira / max(base_ira, 1.0)
            # Brote genuino: al menos 2x la mediana regional y z-score robusto >= 3.0
            if ratio >= 2.0 and z_robusto >= 3.0:
                if mejor_brote is None or ratio > mejor_brote["ratio"]:
                    mejor_brote = {
                        "region": reg,
                        "prom_ira": prom_ira,
                        "pico_ira": pico_ira,
                        "base_ira": base_ira,
                        "ratio": ratio,
                    }

        if mejor_brote is not None:
            prio = 96 if nivel == "categoria_region" else (85 if nivel == "sucursal" else 55)
            candidatos.append((
                prio,
                {
                    "tipo_quiebre": "brote_epidemiologico",
                    "causa": (
                        f"Brote epidemiológico de IRA en región {mejor_brote['region']}: "
                        f"promedio {mejor_brote['prom_ira']:.0f} casos/sem (pico {mejor_brote['pico_ira']:.0f}) "
                        f"vs línea base regional de {mejor_brote['base_ira']:.0f} casos/sem "
                        f"({mejor_brote['ratio']:.1f}x)."
                    ),
                    "tablas_join": ["venta", "sucursal", "reporte_epidemiologico"],
                    "evento_ref": f"brote_{mejor_brote['region']}_{ep['fecha_inicio']}",
                },
            ))

    if candidatos:
        candidatos.sort(key=lambda x: x[0], reverse=True)
        mejor = candidatos[0][1]
    else:
        mejor = {
            "tipo_quiebre": "variacion_no_explicada",
            "causa": "Variación estadística sin evento registrado en las tablas de contexto.",
            "tablas_join": ["venta", "producto", "sucursal"],
            "evento_ref": "ninguno",
        }

    return {
        "tipo_quiebre": mejor["tipo_quiebre"],
        "nivel": nivel,
        "entidad": contexto["entidad"],
        "causa": mejor["causa"],
        "tablas_join": ", ".join(mejor["tablas_join"]),
        "evento_ref": mejor["evento_ref"],
        **{k: v for k, v in ep.items() if k not in ("semana_inicio", "semana_fin")},
    }


def detectar_y_explicar_quiebres(
    series: dict[str, Any],
    cfg: Config | None = None,
) -> pd.DataFrame:
    """Detecta quiebres en series semanales y los explica con joins multi-tabla."""
    cfg = cfg or Config()
    datos = series["datos_limpios"]

    if len(datos["reporte_epidemiologico"]):
        ira_stats = (
            datos["reporte_epidemiologico"]
            .groupby("region")["casos_ira"]
            .agg(
                mediana="median",
                media="mean",
                std="std",
                mad=lambda s: float(np.median(np.abs(s - np.median(s)))),
            )
            .fillna(0.0)
        )
    else:
        ira_stats = pd.DataFrame(columns=["mediana", "media", "std", "mad"])

    hallazgos: list[dict[str, Any]] = []

    # Nivel 1: Sucursal (detecta eventos de sucursal y picos regionales fuertes)
    for (sid, snombre, reg), grp in series["serie_sucursal"].groupby(
        ["sucursal_id", "sucursal_nombre", "region"]
    ):
        eps = detectar_quiebres_serie(grp, cfg.ventana_ma, cfg.z_umbral_quiebre, cfg.pct_umbral_quiebre)
        for ep in eps:
            hallazgos.append(
                _explicar_episodio(
                    ep,
                    {
                        "nivel": "sucursal",
                        "sucursal_id": int(sid),
                        "region": reg,
                        "entidad": f"Sucursal {snombre} ({reg})",
                    },
                    datos,
                    ira_stats,
                )
            )

    # Nivel 2: Producto (detecta promociones, desabastos y sustituciones)
    for (pid, pnom, pa, cat), grp in series["serie_producto"].groupby(
        ["producto_id", "producto_nombre", "principio_activo", "categoria"]
    ):
        eps = detectar_quiebres_serie(grp, cfg.ventana_ma, cfg.z_umbral_quiebre, cfg.pct_umbral_quiebre)
        for ep in eps:
            hallazgos.append(
                _explicar_episodio(
                    ep,
                    {
                        "nivel": "producto",
                        "producto_id": int(pid),
                        "principio_activo": pa,
                        "categoria": cat,
                        "entidad": f"{pnom} ({cat})",
                    },
                    datos,
                    ira_stats,
                )
            )

    # Nivel 3: Categoría x Región (detecta brotes epidemiológicos focalizados)
    for (cat, reg), grp in series["serie_categoria_region"].groupby(["categoria", "region"]):
        eps = detectar_quiebres_serie(grp, cfg.ventana_ma, cfg.z_umbral_quiebre, cfg.pct_umbral_quiebre)
        for ep in eps:
            hallazgos.append(
                _explicar_episodio(
                    ep,
                    {
                        "nivel": "categoria_region",
                        "categoria": cat,
                        "region": reg,
                        "entidad": f"Categoría {cat} · {reg}",
                    },
                    datos,
                    ira_stats,
                )
            )

    if not hallazgos:
        return pd.DataFrame(
            columns=[
                "tipo_quiebre", "nivel", "entidad", "causa", "tablas_join",
                "fecha_inicio", "fecha_fin", "semanas_duracion", "direccion",
                "unidades_observadas", "unidades_esperadas", "efecto_unidades",
                "cambio_pct", "ingresos_observados_q", "ingresos_esperados_q",
                "efecto_dinero_q", "z_score_pico",
            ]
        )

    df_q = pd.DataFrame(hallazgos)

    # Prioriza quiebres explicados con evidencia en tablas de contexto y evita duplicar
    # el mismo evento_ref en niveles menos específicos.
    prioridad_nivel = {"sucursal": 1, "producto": 1, "categoria_region": 2}
    df_q["_prio_nivel"] = df_q["nivel"].map(prioridad_nivel).fillna(3)
    df_q["_explicado"] = (df_q["tipo_quiebre"] != "variacion_no_explicada").astype(int)

    explicados = df_q[df_q["_explicado"] == 1].copy()
    # Si un evento de sucursal o promoción ya se explicó en su nivel exacto, no repetirlo en categoria_region
    refs_exactos = set(
        explicados.loc[explicados["nivel"].isin(["sucursal", "producto"]), "evento_ref"]
    )
    mask_dup = (
        (explicados["nivel"] == "categoria_region")
        & (explicados["tipo_quiebre"].isin(["cambio_sucursal", "promocion"]))
        & (explicados["evento_ref"].isin(refs_exactos))
    )
    explicados = explicados[~mask_dup]

    # También evitar reportar un brote epidemiológico redundante a nivel 'producto' si ya existe a nivel 'categoria_region'
    tiene_brote_cat_reg = (
        (explicados["tipo_quiebre"] == "brote_epidemiologico")
        & (explicados["nivel"] == "categoria_region")
    ).any()
    if tiene_brote_cat_reg:
        explicados = explicados[
            ~((explicados["tipo_quiebre"] == "brote_epidemiologico") & (explicados["nivel"] == "producto"))
        ]

    explicados = explicados.sort_values(
        by=["fecha_inicio", "tipo_quiebre", "efecto_dinero_q"],
        ascending=[True, True, True],
    ).drop(columns=["_prio_nivel", "_explicado", "evento_ref"]).reset_index(drop=True)

    return explicados


# ---------------------------------------------------------------------------
# 3. Ingeniería de variables sin fuga de datos
# ---------------------------------------------------------------------------

def _mapear_promociones_semanales(panel: pd.DataFrame, promocion: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Calcula `promo_activa` y `promo_descuento_pct` por fila del panel."""
    n = len(panel)
    activa = np.zeros(n, dtype=float)
    desc = np.zeros(n, dtype=float)
    if promocion.empty:
        return activa, desc

    sem_ini = panel["semana"].to_numpy()
    sem_fin = (panel["semana"] + pd.Timedelta(days=6)).to_numpy()
    prod_ids = panel["producto_id"].to_numpy()
    cats = panel["categoria"].to_numpy()
    suc_ids = panel["sucursal_id"].to_numpy()

    for _, pr in promocion.iterrows():
        m_fecha = (sem_ini <= pr["fecha_fin"].to_datetime64()) & (sem_fin >= pr["fecha_inicio"].to_datetime64())
        if pd.notna(pr["producto_id"]):
            m_prod = prod_ids == int(pr["producto_id"])
        else:
            m_prod = cats == pr["categoria"]
        if pd.notna(pr["sucursal_id"]):
            m_suc = suc_ids == int(pr["sucursal_id"])
        else:
            m_suc = np.ones(n, dtype=bool)
        mask = m_fecha & m_prod & m_suc
        activa = np.where(mask, 1.0, activa)
        desc = np.where(mask, np.maximum(desc, float(pr["descuento_pct"])), desc)

    return activa, desc


def _mapear_eventos_sucursal(panel: pd.DataFrame, eventos: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Calcula `sucursal_cerrada` y `evento_sucursal_activo` por fila del panel."""
    n = len(panel)
    cerrada = np.zeros(n, dtype=float)
    activo = np.zeros(n, dtype=float)
    if eventos.empty:
        return cerrada, activo

    sem_ini = panel["semana"].to_numpy()
    sem_fin = (panel["semana"] + pd.Timedelta(days=6)).to_numpy()
    suc_ids = panel["sucursal_id"].to_numpy()
    max_fin = pd.Timestamp.max.normalize()

    for _, ev in eventos.iterrows():
        ev_fin = ev["fecha_fin"] if pd.notna(ev["fecha_fin"]) else max_fin
        mask = (
            (suc_ids == int(ev["sucursal_id"]))
            & (sem_ini <= ev_fin.to_datetime64())
            & (sem_fin >= ev["fecha_inicio"].to_datetime64())
        )
        activo = np.where(mask, 1.0, activo)
        if ev["tipo"] in ("cierre_temporal", "remodelacion"):
            cerrada = np.where(mask, 1.0, cerrada)

    return cerrada, activo


def _mapear_abastecimiento(panel: pd.DataFrame, abastecimiento: pd.DataFrame) -> np.ndarray:
    """Marca `desabasto_activo` si hubo pedido `no_surtido`/`parcial` en los 21 días previos (sin futuro)."""
    n = len(panel)
    desab = np.zeros(n, dtype=float)
    if abastecimiento.empty:
        return desab

    fallos = abastecimiento[abastecimiento["estado"].isin(["no_surtido", "parcial"])]
    if fallos.empty:
        return desab

    sem_arr = panel["semana"].to_numpy()
    prod_ids = panel["producto_id"].to_numpy()
    suc_ids = panel["sucursal_id"].to_numpy()

    for _, ab in fallos.iterrows():
        f_ped = ab["fecha_pedido"]
        # Solo afecta semanas >= semana del pedido hasta 21 días después (nunca hacia atrás)
        f_ini = inicio_semana(pd.Series([f_ped])).iloc[0].to_datetime64()
        f_fin = (f_ped + pd.Timedelta(days=21)).to_datetime64()
        mask = (
            (prod_ids == int(ab["producto_id"]))
            & (suc_ids == int(ab["sucursal_id"]))
            & (sem_arr >= f_ini)
            & (sem_arr <= f_fin)
        )
        desab = np.where(mask, 1.0, desab)

    return desab


def _adjuntar_inventario_pasado(panel: pd.DataFrame, inventario: pd.DataFrame) -> pd.DataFrame:
    """Une las existencias más recientes con `inventario.fecha <= semana` (merge_asof hacia atrás)."""
    out = panel.copy()
    if inventario.empty:
        out["existencias_previas"] = 50.0
        out["stock_disponible"] = 1.0
        return out

    inv = inventario[["producto_id", "sucursal_id", "fecha", "existencias"]].copy()
    inv["fecha"] = _a_datetime_ns(inv["fecha"]).dt.normalize()
    inv = inv.sort_values(["fecha", "producto_id", "sucursal_id"]).reset_index(drop=True)
    out["semana"] = _a_datetime_ns(out["semana"]).dt.normalize()
    out_sorted = out.sort_values(["semana", "producto_id", "sucursal_id"]).reset_index(drop=True)

    merged = pd.merge_asof(
        out_sorted,
        inv,
        left_on="semana",
        right_on="fecha",
        by=["producto_id", "sucursal_id"],
        direction="backward",
    )
    merged["existencias_previas"] = merged["existencias"].fillna(50.0).astype(float)
    merged["stock_disponible"] = (merged["existencias_previas"] > 0).astype(float)
    return merged.drop(columns=["fecha", "existencias"], errors="ignore")


def construir_features(
    panel: pd.DataFrame,
    datos: dict[str, pd.DataFrame],
    ventana_ma: int = 4,
    descartar_calentamiento: bool = True,
) -> pd.DataFrame:
    """Construye matriz de features por `(producto_id, sucursal_id, semana)` sin fuga de datos.

    Todas las variables derivadas de ventas (`lag_*`, `ma_*`, `std_*`, `media_hist_pasada`,
    `prod_ma_4`, `suc_ma_4`) usan estrictamente `.shift(1)` o rezagos mayores.
    """
    df = _adjuntar_inventario_pasado(panel, datos["inventario"])
    df = df.sort_values(["producto_id", "sucursal_id", "semana"]).reset_index(drop=True)

    grp = df.groupby(["producto_id", "sucursal_id"], sort=False)["unidades"]
    df["lag_1"] = grp.shift(1)
    df["lag_2"] = grp.shift(2)
    df["lag_4"] = grp.shift(4)
    df["ma_4"] = grp.transform(lambda s: s.shift(1).rolling(ventana_ma, min_periods=1).mean())
    df["std_4"] = grp.transform(lambda s: s.shift(1).rolling(ventana_ma, min_periods=1).std()).fillna(0.0)
    df["ma_8"] = grp.transform(lambda s: s.shift(1).rolling(8, min_periods=1).mean())
    df["media_hist_pasada"] = grp.transform(lambda s: s.shift(1).expanding(min_periods=1).mean())
    df["tendencia_4"] = (df["lag_1"] - df["ma_4"]).fillna(0.0)

    # Velocidad pasada agregada de producto y de sucursal (estrictamente shift(1))
    prod_sem = (
        df.groupby(["producto_id", "semana"], as_index=False)["unidades"]
        .sum()
        .sort_values(["producto_id", "semana"])
    )
    prod_sem["prod_ma_4"] = prod_sem.groupby("producto_id")["unidades"].transform(
        lambda s: s.shift(1).rolling(ventana_ma, min_periods=1).mean()
    )
    df = df.merge(prod_sem[["producto_id", "semana", "prod_ma_4"]], on=["producto_id", "semana"], how="left")

    suc_sem = (
        df.groupby(["sucursal_id", "semana"], as_index=False)["unidades"]
        .sum()
        .sort_values(["sucursal_id", "semana"])
    )
    suc_sem["suc_ma_4"] = suc_sem.groupby("sucursal_id")["unidades"].transform(
        lambda s: s.shift(1).rolling(ventana_ma, min_periods=1).mean()
    )
    df = df.merge(suc_sem[["sucursal_id", "semana", "suc_ma_4"]], on=["sucursal_id", "semana"], how="left")

    # Estacionalidad cíclica
    sem_iso = df["semana"].dt.isocalendar().week.astype(float)
    df["semana_sin"] = np.sin(2.0 * np.pi * sem_iso / 52.0)
    df["semana_cos"] = np.cos(2.0 * np.pi * sem_iso / 52.0)

    # Contexto operativo (promoción, sucursal, abastecimiento)
    promo_act, promo_desc = _mapear_promociones_semanales(df, datos["promocion"])
    df["promo_activa"] = promo_act
    df["promo_descuento_pct"] = promo_desc

    suc_cerr, ev_act = _mapear_eventos_sucursal(df, datos["evento_sucursal"])
    df["sucursal_cerrada"] = suc_cerr
    df["evento_sucursal_activo"] = ev_act

    df["desabasto_activo"] = _mapear_abastecimiento(df, datos["abastecimiento"])

    # Indicador de sustituto sin stock (otro producto del mismo principio activo sin stock en esa sucursal/semana)
    df["_sin_stock"] = ((df["stock_disponible"] == 0.0) | (df["desabasto_activo"] == 1.0)).astype(int)
    pa_sin_stock = df.groupby(["principio_activo", "sucursal_id", "semana"])["_sin_stock"].transform("sum")
    df["sustituto_sin_stock"] = ((pa_sin_stock - df["_sin_stock"]) > 0).astype(float)
    df = df.drop(columns=["_sin_stock"])

    # Reporte epidemiológico por región (solo usa pasado para normalizar)
    if len(datos["reporte_epidemiologico"]):
        re = datos["reporte_epidemiologico"][["region", "semana_inicio", "casos_ira"]].copy()
        re = re.sort_values(["region", "semana_inicio"]).drop_duplicates(["region", "semana_inicio"])
        re["casos_ira_lag1"] = re.groupby("region")["casos_ira"].shift(1).fillna(re["casos_ira"])
        re["_ira_base_pasada"] = re.groupby("region")["casos_ira"].transform(
            lambda s: s.shift(1).expanding(min_periods=1).mean()
        ).fillna(re["casos_ira"])
        re["casos_ira_rel"] = re["casos_ira"] / re["_ira_base_pasada"].clip(lower=1.0)
        df = df.merge(
            re[["region", "semana_inicio", "casos_ira", "casos_ira_lag1", "casos_ira_rel"]],
            left_on=["region", "semana"],
            right_on=["region", "semana_inicio"],
            how="left",
        ).drop(columns=["semana_inicio"])
    else:
        df["casos_ira"] = 0.0
        df["casos_ira_lag1"] = 0.0
        df["casos_ira_rel"] = 1.0

    for col, default in (("casos_ira", 0.0), ("casos_ira_lag1", 0.0), ("casos_ira_rel", 1.0)):
        df[col] = df[col].fillna(default).astype(float)

    # Atributos de catálogo
    df["es_generico"] = (df["laboratorio_tipo"] == "generico").astype(float)
    df["requiere_receta"] = df["requiere_receta"].astype(float)
    df["sucursal_id_cat"] = df["sucursal_id"].astype(str)
    df["producto_id_cat"] = df["producto_id"].astype(str)

    if descartar_calentamiento:
        df = df.dropna(subset=["lag_1", "lag_2", "lag_4", "ma_4", "ma_8", "prod_ma_4", "suc_ma_4"]).copy()

    return df.sort_values(["semana", "producto_id", "sucursal_id"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 4. Validación temporal y modelos de regresión (Criterio 3.3)
# ---------------------------------------------------------------------------

def dividir_temporal(
    df_feat: pd.DataFrame,
    cfg: Config,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    """Divide estrictamente en entrenamiento (pasado) y validación/prueba (últimas H semanas)."""
    semanas_unicas = sorted(df_feat["semana"].unique())
    if len(semanas_unicas) <= cfg.horizonte_semanas:
        raise ValueError(
            f"Historia insuficiente ({len(semanas_unicas)} semanas) para horizonte de "
            f"{cfg.horizonte_semanas} semanas."
        )

    if cfg.fecha_corte:
        corte = inicio_semana(pd.Series([pd.Timestamp(cfg.fecha_corte)])).iloc[0]
    else:
        corte = pd.Timestamp(semanas_unicas[-cfg.horizonte_semanas])

    fin_prueba = corte + pd.Timedelta(weeks=cfg.horizonte_semanas)
    train = df_feat[df_feat["semana"] < corte].copy()
    test = df_feat[(df_feat["semana"] >= corte) & (df_feat["semana"] < fin_prueba)].copy()

    if train.empty or test.empty:
        raise ValueError(
            f"Partición temporal inválida para fecha_corte={corte.date()}: "
            f"train={len(train)}, test={len(test)}."
        )
    if train["semana"].max() >= test["semana"].min():
        raise AssertionError("Fuga temporal detectada: train alcanza o supera fechas de test.")

    return train, test, corte


def construir_modelo(nombre: str) -> Pipeline:
    """Construye Pipeline con preprocesamiento (StandardScaler + OneHotEncoder) ajustado solo en train."""
    if nombre not in MODELOS:
        raise ValueError(f"Modelo desconocido: {nombre!r}. Debe ser uno de {MODELOS}.")

    preprocesador = ColumnTransformer(
        transformers=[
            ("num", StandardScaler(), FEATURES_NUMERICAS),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), FEATURES_CATEGORICAS),
        ],
        remainder="drop",
    )

    regresores = {
        "ridge": Ridge(alpha=15.0, random_state=SEMILLA),
        "random_forest": RandomForestRegressor(
            n_estimators=200,
            max_depth=10,
            min_samples_leaf=4,
            random_state=SEMILLA,
            n_jobs=-1,
        ),
        "gradient_boosting": GradientBoostingRegressor(
            n_estimators=140,
            max_depth=3,
            learning_rate=0.05,
            min_samples_leaf=5,
            subsample=0.85,
            random_state=SEMILLA,
        ),
    }
    return Pipeline([
        ("prep", preprocesador),
        ("regresor", regresores[nombre]),
    ])


def evaluar_modelos(
    train: pd.DataFrame,
    test: pd.DataFrame,
    cfg: Config,
) -> dict[str, Any]:
    """Entrena Ridge, RandomForest y GradientBoosting y los compara contra la línea base ingenua."""
    x_tr, y_tr = train[TODAS_LAS_FEATURES], train["unidades"].to_numpy(dtype=float)
    x_te, y_te = test[TODAS_LAS_FEATURES], test["unidades"].to_numpy(dtype=float)

    # Líneas base ingenuas (sin entrenamiento)
    pred_base_lag1 = np.clip(test["lag_1"].to_numpy(dtype=float), 0.0, None)
    pred_base_ma4 = np.clip(test["ma_4"].to_numpy(dtype=float), 0.0, None)

    mae_base_lag1 = float(mean_absolute_error(y_te, pred_base_lag1))
    rmse_base_lag1 = float(root_mean_squared_error(y_te, pred_base_lag1))
    mae_base_ma4 = float(mean_absolute_error(y_te, pred_base_ma4))
    rmse_base_ma4 = float(root_mean_squared_error(y_te, pred_base_ma4))

    # Referencia principal: línea base ingenua de misma semana anterior (lag_1)
    mae_ref = mae_base_lag1

    filas = [
        {
            "modelo": "linea_base_semana_anterior",
            "tipo": "linea_base",
            "mae": round(mae_base_lag1, 4),
            "rmse": round(rmse_base_lag1, 4),
            "reduccion_mae_vs_base_pct": 0.0,
            "reduccion_mae_vs_ma4_pct": round((1.0 - mae_base_lag1 / max(mae_base_ma4, 1e-9)) * 100.0, 2),
        },
        {
            "modelo": "linea_base_ma4",
            "tipo": "linea_base",
            "mae": round(mae_base_ma4, 4),
            "rmse": round(rmse_base_ma4, 4),
            "reduccion_mae_vs_base_pct": round((1.0 - mae_base_ma4 / max(mae_ref, 1e-9)) * 100.0, 2),
            "reduccion_mae_vs_ma4_pct": 0.0,
        },
    ]

    modelos_ajustados: dict[str, Pipeline] = {}
    predicciones_test: dict[str, np.ndarray] = {
        "linea_base_semana_anterior": pred_base_lag1,
        "linea_base_ma4": pred_base_ma4,
    }
    metricas_modelos: dict[str, dict[str, float]] = {}

    for nombre in MODELOS:
        pipe = construir_modelo(nombre)
        pipe.fit(x_tr, y_tr)
        pred = np.clip(pipe.predict(x_te), 0.0, None)
        mae = float(mean_absolute_error(y_te, pred))
        rmse = float(root_mean_squared_error(y_te, pred))
        red_base = (1.0 - mae / max(mae_ref, 1e-9)) * 100.0
        red_ma4 = (1.0 - mae / max(mae_base_ma4, 1e-9)) * 100.0

        modelos_ajustados[nombre] = pipe
        predicciones_test[nombre] = pred
        metricas_modelos[nombre] = {
            "mae": mae,
            "rmse": rmse,
            "reduccion_mae_vs_base_pct": red_base,
            "reduccion_mae_vs_ma4_pct": red_ma4,
        }
        filas.append({
            "modelo": nombre,
            "tipo": "regresion",
            "mae": round(mae, 4),
            "rmse": round(rmse, 4),
            "reduccion_mae_vs_base_pct": round(red_base, 2),
            "reduccion_mae_vs_ma4_pct": round(red_ma4, 2),
        })

    if cfg.modelo_regresion == "auto":
        elegido = min(MODELOS, key=lambda m: (metricas_modelos[m]["mae"], metricas_modelos[m]["rmse"]))
    else:
        elegido = cfg.modelo_regresion

    tabla_comparativa = pd.DataFrame(filas).sort_values("mae").reset_index(drop=True)

    # Importancia por permutación sobre variables originales (sin fuga, evaluada en test)
    perm = permutation_importance(
        modelos_ajustados[elegido],
        x_te,
        y_te,
        scoring="neg_mean_absolute_error",
        n_repeats=10,
        random_state=SEMILLA,
    )
    importancia = (
        pd.DataFrame({
            "variable": TODAS_LAS_FEATURES,
            "importancia_mae": perm.importances_mean,
            "desv_std": perm.importances_std,
        })
        .sort_values("importancia_mae", ascending=False)
        .reset_index(drop=True)
    )

    # Coeficientes o importancias nativas del modelo elegido
    prep = modelos_ajustados[elegido].named_steps["prep"]
    reg = modelos_ajustados[elegido].named_steps["regresor"]
    nombres_transformados = list(prep.get_feature_names_out())
    if hasattr(reg, "coef_"):
        valores_nativos = np.asarray(reg.coef_, dtype=float)
    elif hasattr(reg, "feature_importances_"):
        valores_nativos = np.asarray(reg.feature_importances_, dtype=float)
    else:
        valores_nativos = np.zeros(len(nombres_transformados), dtype=float)

    importancia_nativa = (
        pd.DataFrame({
            "feature_transformada": nombres_transformados,
            "valor": valores_nativos,
            "magnitud": np.abs(valores_nativos),
        })
        .sort_values("magnitud", ascending=False)
        .reset_index(drop=True)
    )

    return {
        "modelo_elegido": elegido,
        "modelo_validacion": modelos_ajustados[elegido],
        "modelos_validacion": modelos_ajustados,
        "tabla_comparativa": tabla_comparativa,
        "predicciones_test": predicciones_test,
        "metricas_modelos": metricas_modelos,
        "importancia_permutacion": importancia,
        "importancia_nativa": importancia_nativa,
        "linea_base_mae": mae_ref,
        "linea_base_ma4_mae": mae_base_ma4,
    }


# ---------------------------------------------------------------------------
# 5. Pronóstico futuro y decisiones de negocio
# ---------------------------------------------------------------------------

def pronosticar_futuro(
    modelo_final: Pipeline,
    panel_historico: pd.DataFrame,
    datos: dict[str, pd.DataFrame],
    cfg: Config,
) -> pd.DataFrame:
    """Pronostica recursivamente las próximas `horizonte_semanas` semanas por `(producto, sucursal)`."""
    ultima_semana = panel_historico["semana"].max()
    semanas_futuras = [
        ultima_semana + pd.Timedelta(weeks=w) for w in range(1, cfg.horizonte_semanas + 1)
    ]

    # Metadatos estáticos de combinaciones activas (sucursales abiertas)
    ultimas_filas = (
        panel_historico.sort_values("semana")
        .groupby(["producto_id", "sucursal_id"], as_index=False)
        .last()
    )
    sucursales_abiertas = set(
        datos["sucursal"].loc[datos["sucursal"]["estado"] == "abierta", "sucursal_id"].astype(int)
    )
    if sucursales_abiertas:
        ultimas_filas = ultimas_filas[ultimas_filas["sucursal_id"].isin(sucursales_abiertas)].copy()

    # Último valor conocido de casos_ira por región para proyectar si no hay reporte futuro
    if len(datos["reporte_epidemiologico"]):
        re_ext = datos["reporte_epidemiologico"].copy()
        ultimo_ira_region = (
            re_ext.sort_values("semana_inicio").groupby("region")["casos_ira"].last().to_dict()
        )
        filas_re_futuras = []
        for reg, val in ultimo_ira_region.items():
            for sem in semanas_futuras:
                existe = (
                    (re_ext["region"] == reg) & (re_ext["semana_inicio"] == sem)
                ).any()
                if not existe:
                    filas_re_futuras.append({"reporte_id": -1, "region": reg, "semana_inicio": sem, "casos_ira": val})
        if filas_re_futuras:
            re_ext = pd.concat([re_ext, pd.DataFrame(filas_re_futuras)], ignore_index=True)
    else:
        re_ext = datos["reporte_epidemiologico"].copy()

    # Para planificar compras pronosticamos demanda sin quiebre de stock asumido (existencias > 0)
    datos_futuro = {**datos, "reporte_epidemiologico": re_ext}
    panel_acum = panel_historico.copy()
    pronosticos_semanales: list[pd.DataFrame] = []

    cols_base = [
        "producto_id", "sucursal_id", "sucursal_nombre", "region", "fecha_apertura", "estado",
        "producto_nombre", "principio_activo", "laboratorio_id", "presentacion", "categoria",
        "precio_venta", "costo", "requiere_receta", "laboratorio_nombre", "laboratorio_tipo",
    ]
    base_combo = ultimas_filas[cols_base].copy()

    for sem in semanas_futuras:
        paso = base_combo.copy()
        paso["semana"] = sem
        paso["unidades"] = 0.0
        paso["ingresos"] = 0.0
        paso["margen"] = 0.0
        paso["num_ventas"] = 0
        paso["descuento_promedio"] = 0.0

        combinado = pd.concat([panel_acum, paso], ignore_index=True)
        feat_comb = construir_features(
            combinado,
            datos_futuro,
            ventana_ma=cfg.ventana_ma,
            descartar_calentamiento=False,
        )
        feat_sem = feat_comb[feat_comb["semana"] == sem].copy()
        for col in ("lag_1", "lag_2", "lag_4", "ma_4", "ma_8", "media_hist_pasada", "prod_ma_4", "suc_ma_4"):
            feat_sem[col] = feat_sem[col].fillna(0.0)
        # Demanda sin restricción artificial de stock para dimensionar compras
        feat_sem["stock_disponible"] = 1.0
        feat_sem["desabasto_activo"] = 0.0

        pred_u = np.clip(modelo_final.predict(feat_sem[TODAS_LAS_FEATURES]), 0.0, None)
        feat_sem["unidades_pronosticadas"] = pred_u
        feat_sem["ingresos_pronosticados_q"] = pred_u * feat_sem["precio_venta"]

        pronosticos_semanales.append(
            feat_sem[
                [
                    "semana", "producto_id", "producto_nombre", "categoria",
                    "sucursal_id", "sucursal_nombre", "region",
                    "precio_venta", "costo", "unidades_pronosticadas", "ingresos_pronosticados_q",
                ]
            ].copy()
        )

        # Retroalimentar el panel acumulado con la predicción de la semana `sem`
        paso_pred = paso.merge(
            feat_sem[["producto_id", "sucursal_id", "unidades_pronosticadas", "ingresos_pronosticados_q"]],
            on=["producto_id", "sucursal_id"],
            how="left",
        )
        paso_pred["unidades"] = paso_pred["unidades_pronosticadas"].fillna(0.0)
        paso_pred["ingresos"] = paso_pred["ingresos_pronosticados_q"].fillna(0.0)
        paso_pred = paso_pred.drop(columns=["unidades_pronosticadas", "ingresos_pronosticados_q"])
        panel_acum = pd.concat([panel_acum, paso_pred], ignore_index=True)

    return pd.concat(pronosticos_semanales, ignore_index=True).sort_values(
        ["semana", "producto_id", "sucursal_id"]
    ).reset_index(drop=True)


def generar_tabla_compras(
    pronostico: pd.DataFrame,
    panel_historico: pd.DataFrame,
    datos: dict[str, pd.DataFrame],
    cfg: Config,
) -> pd.DataFrame:
    """Genera la tabla de compras recomendada a H semanas considerando inventario y stock de seguridad."""
    agg_pron = (
        pronostico.groupby(
            ["producto_id", "producto_nombre", "categoria", "sucursal_id", "sucursal_nombre", "region", "costo", "precio_venta"],
            as_index=False,
        )
        .agg(
            pronostico_semanas=("unidades_pronosticadas", "sum"),
            ingresos_esperados_q=("ingresos_pronosticados_q", "sum"),
        )
    )

    # Desviación estándar semanal histórica por (producto, sucursal)
    hist_std = (
        panel_historico.groupby(["producto_id", "sucursal_id"], as_index=False)["unidades"]
        .agg(std_semanal="std", promedio_semanal="mean")
        .fillna(0.0)
    )

    # Existencias más recientes por (producto, sucursal)
    if len(datos["inventario"]):
        inv_actual = (
            datos["inventario"]
            .sort_values("fecha")
            .groupby(["producto_id", "sucursal_id"], as_index=False)
            .last()[["producto_id", "sucursal_id", "existencias"]]
            .rename(columns={"existencias": "existencias_actuales"})
        )
    else:
        inv_actual = pd.DataFrame(columns=["producto_id", "sucursal_id", "existencias_actuales"])

    tabla = (
        agg_pron
        .merge(hist_std, on=["producto_id", "sucursal_id"], how="left")
        .merge(inv_actual, on=["producto_id", "sucursal_id"], how="left")
    )
    tabla["std_semanal"] = tabla["std_semanal"].fillna(0.0)
    tabla["existencias_actuales"] = tabla["existencias_actuales"].fillna(0.0).clip(lower=0.0)

    # Stock de seguridad: máximo entre factor * std * sqrt(H) y porcentaje mínimo del pronóstico
    ss_std = cfg.factor_stock_seguridad * tabla["std_semanal"] * math.sqrt(cfg.horizonte_semanas)
    ss_pct = cfg.min_pct_stock_seguridad * tabla["pronostico_semanas"]
    tabla["stock_seguridad"] = np.ceil(np.maximum(ss_std, ss_pct)).astype(int)
    tabla["demanda_objetivo"] = np.ceil(tabla["pronostico_semanas"]).astype(int) + tabla["stock_seguridad"]
    tabla["cantidad_a_pedir"] = np.maximum(
        0,
        np.ceil(tabla["demanda_objetivo"] - tabla["existencias_actuales"]).astype(int),
    )
    tabla["costo_pedido_q"] = (tabla["cantidad_a_pedir"] * tabla["costo"]).round(2)

    demanda_sem = np.maximum(tabla["pronostico_semanas"] / max(cfg.horizonte_semanas, 1), 0.05)
    tabla["cobertura_actual_semanas"] = (tabla["existencias_actuales"] / demanda_sem).round(2)
    tabla["prioridad"] = np.where(
        (tabla["cantidad_a_pedir"] > 0) & (tabla["cobertura_actual_semanas"] < 2.0),
        "alta",
        np.where(tabla["cantidad_a_pedir"] > 0, "media", "cubierto"),
    )

    tabla["pronostico_semanas"] = tabla["pronostico_semanas"].round(2)
    tabla["ingresos_esperados_q"] = tabla["ingresos_esperados_q"].round(2)
    tabla["existencias_actuales"] = tabla["existencias_actuales"].astype(int)

    cols = [
        "producto_id", "producto_nombre", "categoria",
        "sucursal_id", "sucursal_nombre", "region",
        "pronostico_semanas", "stock_seguridad", "existencias_actuales",
        "cantidad_a_pedir", "costo_pedido_q", "cobertura_actual_semanas", "prioridad",
    ]
    return tabla[cols].sort_values(
        ["cantidad_a_pedir", "costo_pedido_q"], ascending=[False, False]
    ).reset_index(drop=True)


def generar_decisiones_negocio(
    quiebres: pd.DataFrame,
    tabla_compras: pd.DataFrame,
    datos: dict[str, pd.DataFrame],
) -> list[dict[str, Any]]:
    """Genera >= 3 decisiones concretas de precio/promoción derivadas dinámicamente de los quiebres."""
    decisiones: list[dict[str, Any]] = []
    prod_lab = datos["producto"].merge(
        datos["laboratorio"].rename(columns={"nombre": "lab_nombre", "tipo": "lab_tipo"}),
        on="laboratorio_id",
        how="left",
    )

    # Decisión basada en brotes epidemiológicos
    brotes = quiebres[quiebres["tipo_quiebre"] == "brote_epidemiologico"] if len(quiebres) else pd.DataFrame()
    if len(brotes):
        top = brotes.sort_values("efecto_dinero_q", ascending=False).iloc[0]
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "precio_y_margen",
            "quiebre_origen": "brote_epidemiologico",
            "entidad": top["entidad"],
            "decision": (
                f"No aplicar descuentos promocionales en {top['entidad']} durante alertas epidemiológicas "
                f"y activar reabasto preventivo al detectar alzas de casos IRA."
            ),
            "justificacion": (
                f"En el brote detectado ({top['fecha_inicio']} a {top['fecha_fin']}), la demanda creció "
                f"{top['cambio_pct']:+.1f}% ({top['efecto_unidades']:+.0f} unidades, "
                f"Q{top['efecto_dinero_q']:+,.2f}) sin requerir rebajas de precio. "
                f"Mantener precio de lista protege el margen bruto mientras el stock de seguridad absorbe el pico."
            ),
        })

    # Decisión basada en desabasto de laboratorio
    desab = quiebres[quiebres["tipo_quiebre"] == "desabasto_laboratorio"] if len(quiebres) else pd.DataFrame()
    if len(desab):
        caidas = desab[desab["direccion"] == "caida"]
        ref = caidas.sort_values("efecto_dinero_q").iloc[0] if len(caidas) else desab.iloc[0]
        # Buscar genéricos equivalentes dinámicamente por principio_activo
        sust_txt = "equivalentes genéricos del mismo principio activo"
        if len(prod_lab):
            nombre_ent = str(ref["entidad"]).split(" (")[0]
            match_p = prod_lab[prod_lab["nombre"] == nombre_ent]
            if len(match_p):
                pa = match_p["principio_activo"].iloc[0]
                equivs = prod_lab[
                    (prod_lab["principio_activo"] == pa) & (prod_lab["nombre"] != nombre_ent)
                ]
                if len(equivs):
                    lista_eq = ", ".join(
                        f"{r['nombre']} ({r['lab_nombre']}, Q{r['precio_venta']:.2f})"
                        for _, r in equivs.iterrows()
                    )
                    sust_txt = f"{lista_eq} (principio activo '{pa}')"
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "promocion_sustitucion",
            "quiebre_origen": "desabasto_laboratorio",
            "entidad": ref["entidad"],
            "decision": (
                f"Impulsar activamente {sust_txt} con visibilidad en punto de venta y descuento "
                f"moderado (5%-10%) ante cualquier pedido 'no_surtido' o 'parcial' del proveedor principal."
            ),
            "justificacion": (
                f"El quiebre por desabasto ({ref['fecha_inicio']} a {ref['fecha_fin']}) generó un impacto "
                f"de {ref['efecto_unidades']:+.0f} unidades (Q{ref['efecto_dinero_q']:+,.2f}). "
                f"Capturar esa demanda con el equivalente disponible evita pérdida de clientes y mejora la rotación."
            ),
        })

    # Decisión basada en promociones detectadas
    promos = quiebres[quiebres["tipo_quiebre"] == "promocion"] if len(quiebres) else pd.DataFrame()
    if len(promos):
        top = promos.sort_values("efecto_unidades", ascending=False).iloc[0]
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "calibracion_promocional",
            "quiebre_origen": "promocion",
            "entidad": top["entidad"],
            "decision": (
                f"Sustituir descuentos planos altos en {top['entidad']} por promociones escalonadas "
                f"(p. ej. 2da unidad con descuento o combo) y reducir el pedido de reposición "
                f"en la última semana de vigencia promocional."
            ),
            "justificacion": (
                f"La promoción en {top['entidad']} ({top['fecha_inicio']} a {top['fecha_fin']}) elevó el "
                f"volumen {top['cambio_pct']:+.1f}% ({top['efecto_unidades']:+.0f} unidades, "
                f"Q{top['efecto_dinero_q']:+,.2f}). Calibrar el descuento preserva margen unitario y "
                f"evita sobrestock al normalizarse la demanda post-promoción."
            ),
        })

    # Decisión basada en cambios de sucursal
    evs = quiebres[quiebres["tipo_quiebre"] == "cambio_sucursal"] if len(quiebres) else pd.DataFrame()
    if len(evs):
        top = evs.sort_values("efecto_dinero_q").iloc[0]
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "contingencia_sucursal",
            "quiebre_origen": "cambio_sucursal",
            "entidad": top["entidad"],
            "decision": (
                f"Ante cierres temporales o remodelaciones en {top['entidad']}, pausar compras de reposición "
                f"para esa sede y emitir cupones de traslado (10%) canjeables en otras sucursales de la misma región."
            ),
            "justificacion": (
                f"El evento registrado ({top['fecha_inicio']} a {top['fecha_fin']}) provocó una variación "
                f"de {top['efecto_unidades']:+.0f} unidades (Q{top['efecto_dinero_q']:+,.2f}). "
                f"Redirigir clientes y transferir inventario temporalmente minimiza la pérdida de ventas."
            ),
        })

    # Garantizar al menos 3 decisiones concretas incluso si una BD tuviera menos de 3 tipos de quiebres
    if len(decisiones) < 3 and len(tabla_compras):
        sobrestock = tabla_compras[
            (tabla_compras["cantidad_a_pedir"] == 0) & (tabla_compras["cobertura_actual_semanas"] >= 8.0)
        ]
        if len(sobrestock):
            s0 = sobrestock.sort_values("cobertura_actual_semanas", ascending=False).iloc[0]
            decisiones.append({
                "id": len(decisiones) + 1,
                "tipo": "promocion_liquidacion",
                "quiebre_origen": "inventario_excedente",
                "entidad": f"{s0['producto_nombre']} · {s0['sucursal_nombre']}",
                "decision": (
                    f"Activar promoción temporal (15%-20%) en {s0['producto_nombre']} en "
                    f"{s0['sucursal_nombre']} para acelerar rotación de inventario excedente."
                ),
                "justificacion": (
                    f"Actualmente registra {s0['existencias_actuales']} unidades en existencia "
                    f"({s0['cobertura_actual_semanas']:.1f} semanas de cobertura frente al pronóstico)."
                ),
            })

    if len(decisiones) < 3 and len(tabla_compras):
        alta = tabla_compras[tabla_compras["prioridad"] == "alta"]
        ref_t = alta.iloc[0] if len(alta) else tabla_compras.iloc[0]
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "proteccion_precio_alta_demanda",
            "quiebre_origen": "demanda_pronosticada",
            "entidad": f"{ref_t['producto_nombre']} · {ref_t['sucursal_nombre']}",
            "decision": (
                f"Mantener precio sin descuentos en {ref_t['producto_nombre']} ({ref_t['sucursal_nombre']}) "
                f"mientras se completa el pedido urgente de {int(ref_t['cantidad_a_pedir'])} unidades."
            ),
            "justificacion": (
                f"Cobertura actual de {ref_t['cobertura_actual_semanas']:.1f} semanas frente a un pronóstico "
                f"de {ref_t['pronostico_semanas']:.1f} unidades; descontar aceleraría un quiebre de stock."
            ),
        })

    if len(decisiones) < 3 and len(tabla_compras):
        top_rev = tabla_compras.sort_values("pronostico_semanas", ascending=False).iloc[0]
        decisiones.append({
            "id": len(decisiones) + 1,
            "tipo": "paquete_fidelizacion",
            "quiebre_origen": "rotacion_constante",
            "entidad": f"{top_rev['producto_nombre']} · {top_rev['sucursal_nombre']}",
            "decision": (
                f"Incluir {top_rev['producto_nombre']} como producto ancla en paquetes de venta cruzada "
                f"sin reducir su precio individual en {top_rev['sucursal_nombre']}."
            ),
            "justificacion": (
                f"Es uno de los productos de mayor demanda pronosticada ({top_rev['pronostico_semanas']:.1f} "
                f"unidades en el próximo horizonte), ideal para traccionar categorías complementarias."
            ),
        })

    return decisiones


# ---------------------------------------------------------------------------
# 6. Orquestador principal
# ---------------------------------------------------------------------------

def ejecutar(datos: dict[str, pd.DataFrame], cfg: Config | None = None) -> dict[str, Any]:
    """Ejecuta el pipeline completo: limpieza, quiebres, features, validación temporal, pronóstico y BI."""
    cfg = cfg or Config()
    cfg.validar()

    series = construir_series_semanales(datos, cfg)
    quiebres = detectar_y_explicar_quiebres(series, cfg)
    df_feat = construir_features(series["panel"], series["datos_limpios"], ventana_ma=cfg.ventana_ma)

    train, test, fecha_corte = dividir_temporal(df_feat, cfg)
    eval_res = evaluar_modelos(train, test, cfg)

    # Reentrenar el modelo ganador con toda la historia disponible para pronosticar el futuro
    modelo_final = construir_modelo(eval_res["modelo_elegido"])
    modelo_final.fit(df_feat[TODAS_LAS_FEATURES], df_feat["unidades"].to_numpy(dtype=float))

    pronostico = pronosticar_futuro(modelo_final, series["panel"], series["datos_limpios"], cfg)
    tabla_compras = generar_tabla_compras(pronostico, series["panel"], series["datos_limpios"], cfg)
    decisiones = generar_decisiones_negocio(quiebres, tabla_compras, series["datos_limpios"])

    elegido = eval_res["modelo_elegido"]
    met_elegido = eval_res["metricas_modelos"][elegido]

    resumen = {
        "fecha_corte": fecha_corte.date().isoformat(),
        "horizonte_semanas": cfg.horizonte_semanas,
        "semanas_entrenamiento": int(train["semana"].nunique()),
        "semanas_prueba": int(test["semana"].nunique()),
        "filas_entrenamiento": int(len(train)),
        "filas_prueba": int(len(test)),
        "modelo_elegido": elegido,
        "mae_elegido": round(met_elegido["mae"], 4),
        "rmse_elegido": round(met_elegido["rmse"], 4),
        "mae_linea_base": round(eval_res["linea_base_mae"], 4),
        "mae_linea_base_ma4": round(eval_res["linea_base_ma4_mae"], 4),
        "reduccion_mae_vs_base_pct": round(met_elegido["reduccion_mae_vs_base_pct"], 2),
        "reduccion_mae_vs_ma4_pct": round(met_elegido["reduccion_mae_vs_ma4_pct"], 2),
        "quiebres_detectados": int(len(quiebres)),
        "tipos_quiebre_detectados": sorted(quiebres["tipo_quiebre"].unique().tolist()) if len(quiebres) else [],
        "total_unidades_a_pedir": int(tabla_compras["cantidad_a_pedir"].sum()),
        "costo_total_compras_q": round(float(tabla_compras["costo_pedido_q"].sum()), 2),
        "num_decisiones": len(decisiones),
        "parametros": asdict(cfg),
    }

    if cfg.salida_dir:
        out_dir = Path(cfg.salida_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "resumen_pronostico.json").write_text(
            json.dumps(
                {
                    "resumen": resumen,
                    "comparacion_modelos": eval_res["tabla_comparativa"].to_dict(orient="records"),
                    "quiebres": quiebres.to_dict(orient="records"),
                    "decisiones": decisiones,
                },
                indent=2,
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )
        tabla_compras.to_csv(out_dir / "tabla_compras.csv", index=False)
        pronostico.to_csv(out_dir / "pronostico_semanal.csv", index=False)

    return {
        "resumen": resumen,
        "series": series,
        "quiebres": quiebres,
        "features": df_feat,
        "train": train,
        "test": test,
        "fecha_corte": fecha_corte,
        "evaluacion": eval_res,
        "modelo_final": modelo_final,
        "pronostico": pronostico,
        "tabla_compras": tabla_compras,
        "decisiones": decisiones,
    }


def main() -> None:
    url = os.environ.get("DB_URL")
    if not url:
        raise SystemExit("Falta la variable de entorno DB_URL")
    cfg = Config.desde_entorno()
    r = ejecutar(cargar_datos(url), cfg)
    res = r["resumen"]

    print("=== Resumen de Pronóstico (Módulo 10) ===")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    print("\n=== Comparativa de Modelos (Validación Temporal) ===")
    print(r["evaluacion"]["tabla_comparativa"].to_string(index=False))
    print("\n=== Quiebres Detectados y Explicados ===")
    if len(r["quiebres"]):
        cols = ["tipo_quiebre", "entidad", "fecha_inicio", "fecha_fin", "efecto_unidades", "efecto_dinero_q"]
        print(r["quiebres"][cols].to_string(index=False))
    else:
        print("Sin quiebres detectados.")
    print("\n=== Top 15 Compras Recomendadas (próximas semanas) ===")
    print(r["tabla_compras"].head(15).to_string(index=False))
    print("\n=== Decisiones de Precio y Promoción ===")
    for d in r["decisiones"]:
        print(f"{d['id']}. [{d['tipo']}] {d['decision']}\n   Justificación: {d['justificacion']}")


if __name__ == "__main__":
    main()
