"""Módulo 12 · Reglas de asociación (Apriori / FP-Growth), evaluación temporal y exportación JSON.

Uso desde la raíz del repositorio:
  DB_URL=postgresql+psycopg://robotin_gerente:<clave>@localhost:5433/farmacia python -m fase2.reglas.reglas

Todos los parámetros se leen de variables de entorno (ver Config) para correr sin editar código
contra cualquier base de datos nueva con el esquema de la farmacia.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from mlxtend.frequent_patterns import apriori, association_rules, fpgrowth

ALGORITMOS_VALIDOS = ("fpgrowth", "apriori")
NIVELES_VALIDOS = ("producto", "principio_activo", "categoria")

AVISO_NEGOCIO = (
    "Las recomendaciones de productos relacionados tienen fines comerciales y de apoyo en mostrador; "
    "no sustituyen a la tarjeta de Medicina ni el criterio de un profesional de la salud."
)


@dataclass
class Config:
    algoritmo: str = "fpgrowth"              # fpgrowth | apriori
    nivel_canasta: str = "producto"          # producto | principio_activo | categoria
    min_soporte: float = 0.01                # soporte mínimo sobre canastas
    min_confianza: float = 0.20              # confianza mínima de la regla
    min_lift: float = 1.0                    # filtro estricto: lift > min_lift (descarta <= 1)
    max_len_itemset: int = 3                 # tamaño máximo de conjuntos frecuentes
    semanas_prueba: int = 8                  # ventana temporal de prueba (últimas N semanas)
    fecha_corte: str = ""                    # YYYY-MM-DD (vacío = automática por semanas_prueba)
    top_k: int = 5                           # evaluación HitRate@k (por defecto @5)
    min_combos: int = 3                      # mínimo de combos/acomodos propuestos
    descuento_combo_pct: float = 10.0        # descuento sugerido máximo si el margen lo soporta
    directorio_salida: str = "models/reglas"

    @classmethod
    def desde_entorno(cls) -> "Config":
        c, e = cls(), os.environ
        mapa: list[tuple[str, type]] = [
            ("algoritmo", str),
            ("nivel_canasta", str),
            ("min_soporte", float),
            ("min_confianza", float),
            ("min_lift", float),
            ("max_len_itemset", int),
            ("semanas_prueba", int),
            ("fecha_corte", str),
            ("top_k", int),
            ("min_combos", int),
            ("descuento_combo_pct", float),
            ("directorio_salida", str),
        ]
        for nombre, tipo in mapa:
            val = e.get(nombre.upper())
            if val is not None and val.strip() != "":
                setattr(c, nombre, tipo(val.strip()))
        c.validar()
        return c

    def validar(self) -> None:
        self.algoritmo = self.algoritmo.lower().strip()
        self.nivel_canasta = self.nivel_canasta.lower().strip()
        if self.algoritmo not in ALGORITMOS_VALIDOS:
            raise ValueError(f"ALGORITMO inválido ({self.algoritmo}); use uno de {ALGORITMOS_VALIDOS}.")
        if self.nivel_canasta not in NIVELES_VALIDOS:
            raise ValueError(f"NIVEL_CANASTA inválido ({self.nivel_canasta}); use uno de {NIVELES_VALIDOS}.")
        if not (0.0 < self.min_soporte < 1.0):
            raise ValueError(f"MIN_SOPORTE fuera de rango (0, 1): {self.min_soporte}")
        if not (0.0 < self.min_confianza <= 1.0):
            raise ValueError(f"MIN_CONFIANZA fuera de rango (0, 1]: {self.min_confianza}")
        if self.min_lift < 1.0:
            raise ValueError("MIN_LIFT debe ser >= 1.0 para descartar reglas con lift <= 1.")
        if self.top_k < 1:
            raise ValueError("TOP_K debe ser >= 1.")


# ---------------------------------------------------------------------------
# 1. Carga de datos desde PostgreSQL (DB_URL) o DataFrames en memoria
# ---------------------------------------------------------------------------


def cargar_datos(db_url: str) -> dict[str, pd.DataFrame]:
    """Carga las tablas necesarias de farmacia en solo lectura vía SQLAlchemy."""
    import sqlalchemy as sa

    motor = sa.create_engine(db_url)
    consultas = {
        "venta": "SELECT venta_id, fecha, sucursal_id, cliente_id, total FROM farmacia.venta",
        "detalle_venta": (
            "SELECT venta_id, producto_id, cantidad, precio_unitario, descuento "
            "FROM farmacia.detalle_venta"
        ),
        "producto": (
            "SELECT producto_id, nombre, principio_activo, presentacion, categoria, "
            "precio_venta, costo, requiere_receta FROM farmacia.producto"
        ),
        "inventario": (
            "SELECT producto_id, sucursal_id, fecha, existencias FROM farmacia.inventario"
        ),
        "sucursal": "SELECT sucursal_id, nombre, region, estado FROM farmacia.sucursal",
        "promocion": (
            "SELECT promocion_id, nombre, producto_id, categoria, sucursal_id, "
            "fecha_inicio, fecha_fin, descuento_pct FROM farmacia.promocion"
        ),
        "reporte_epidemiologico": (
            "SELECT region, semana_inicio, casos_ira FROM farmacia.reporte_epidemiologico"
        ),
    }
    datos: dict[str, pd.DataFrame] = {}
    with motor.connect() as con:
        for clave, sql in consultas.items():
            try:
                datos[clave] = pd.read_sql(sa.text(sql), con)
            except Exception:
                # Tablas de contexto opcionales (promocion / reporte_epidemiologico) si un esquema mínimo las omite
                if clave in ("promocion", "reporte_epidemiologico", "sucursal"):
                    datos[clave] = pd.DataFrame()
                else:
                    raise
    return datos


# ---------------------------------------------------------------------------
# 2. Catálogo enriquecido con disponibilidad actual y márgenes
# ---------------------------------------------------------------------------


def construir_catalogo_productos(datos: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Enriquece cada producto con margen unitario, margen % y existencias actuales más recientes."""
    prod = datos["producto"].copy()
    prod["precio_venta"] = prod["precio_venta"].astype(float)
    prod["costo"] = prod["costo"].astype(float)
    prod["requiere_receta"] = prod["requiere_receta"].astype(bool)
    prod["margen_unitario"] = (prod["precio_venta"] - prod["costo"]).round(2)
    prod["margen_pct"] = (
        (prod["margen_unitario"] / prod["precio_venta"].replace(0, np.nan)).fillna(0.0) * 100.0
    ).round(2)

    inv = datos.get("inventario", pd.DataFrame())
    if inv is not None and not inv.empty:
        inv_copy = inv.copy()
        inv_copy["fecha"] = pd.to_datetime(inv_copy["fecha"])
        inv_copy["existencias"] = inv_copy["existencias"].astype(int)
        # Última foto por producto y sucursal (igual que v_inventario_actual)
        ult = (
            inv_copy.sort_values("fecha")
            .groupby(["producto_id", "sucursal_id"], as_index=False)
            .last()
        )
        stock_agg = (
            ult.groupby("producto_id", as_index=False)
            .agg(
                existencias_totales=("existencias", "sum"),
                sucursales_con_stock=("existencias", lambda s: int((s > 0).sum())),
            )
        )
        prod = prod.merge(stock_agg, on="producto_id", how="left")
        prod["existencias_totales"] = prod["existencias_totales"].fillna(0).astype(int)
        prod["sucursales_con_stock"] = prod["sucursales_con_stock"].fillna(0).astype(int)
    else:
        prod["existencias_totales"] = 0
        prod["sucursales_con_stock"] = 0

    prod["disponible"] = prod["existencias_totales"] > 0
    return prod


def _columna_nivel(nivel_canasta: str) -> str:
    if nivel_canasta == "producto":
        return "nombre"
    if nivel_canasta == "principio_activo":
        return "principio_activo"
    if nivel_canasta == "categoria":
        return "categoria"
    raise ValueError(f"Nivel de canasta no soportado: {nivel_canasta}")


# ---------------------------------------------------------------------------
# 3. Construcción de canastas y división temporal estricta
# ---------------------------------------------------------------------------


def preparar_transacciones(
    datos: dict[str, pd.DataFrame],
    nivel_canasta: str = "producto",
) -> pd.DataFrame:
    """Devuelve DataFrame con columnas [venta_id, fecha, items (list[str])] ordenado por fecha."""
    ventas = datos["venta"][["venta_id", "fecha"]].copy()
    ventas["fecha"] = pd.to_datetime(ventas["fecha"])

    col_item = _columna_nivel(nivel_canasta)
    prod = datos["producto"][["producto_id", col_item]].copy()
    prod[col_item] = prod[col_item].astype(str).str.strip()

    detalle = datos["detalle_venta"][["venta_id", "producto_id"]].drop_duplicates()
    unido = detalle.merge(prod, on="producto_id", how="inner").merge(ventas, on="venta_id", how="inner")
    # Excluir valores placeholder como "no aplica" cuando se usa nivel principio_activo
    if nivel_canasta == "principio_activo":
        unido = unido[unido[col_item].str.lower() != "no aplica"]

    canastas = (
        unido.groupby(["venta_id", "fecha"], as_index=False)[col_item]
        .agg(lambda s: sorted(set(s)))
        .rename(columns={col_item: "items"})
        .sort_values(["fecha", "venta_id"])
        .reset_index(drop=True)
    )
    return canastas


def dividir_temporal(
    canastas: pd.DataFrame,
    semanas_prueba: int = 8,
    fecha_corte: str = "",
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    """Partición estrictamente temporal: entrenamiento < fecha_corte <= prueba."""
    if canastas.empty:
        raise ValueError("No hay canastas disponibles para dividir.")

    fecha_min = canastas["fecha"].min()
    fecha_max = canastas["fecha"].max()

    if fecha_corte and fecha_corte.strip():
        corte = pd.Timestamp(fecha_corte.strip())
    else:
        corte = fecha_max - pd.Timedelta(weeks=semanas_prueba)
        # Si la serie histórica es muy corta, usar el percentil 80 temporal
        if corte <= fecha_min:
            corte = fecha_min + (fecha_max - fecha_min) * 0.80

    train = canastas[canastas["fecha"] < corte].copy().reset_index(drop=True)
    test = canastas[canastas["fecha"] >= corte].copy().reset_index(drop=True)

    if train.empty or test.empty:
        raise ValueError(
            f"La fecha de corte {corte.date()} deja entrenamiento ({len(train)}) o prueba ({len(test)}) vacío."
        )
    return train, test, corte


# ---------------------------------------------------------------------------
# 4. Minado de reglas con Apriori / FP-Growth (mlxtend)
# ---------------------------------------------------------------------------


def _codificar_canastas(transacciones: list[list[str]]) -> pd.DataFrame:
    """Codifica una lista de canastas en una matriz booleana (transacción x ítem)."""
    items_unicos = sorted({item for canasta in transacciones for item in canasta})
    idx = {item: j for j, item in enumerate(items_unicos)}
    matriz = np.zeros((len(transacciones), len(items_unicos)), dtype=bool)
    for i, canasta in enumerate(transacciones):
        for item in canasta:
            matriz[i, idx[item]] = True
    return pd.DataFrame(matriz, columns=items_unicos)


def minar_reglas(
    transacciones: list[list[str]],
    algoritmo: str = "fpgrowth",
    min_soporte: float = 0.01,
    min_confianza: float = 0.20,
    min_lift: float = 1.0,
    max_len_itemset: int = 3,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Mina conjuntos frecuentes y reglas de asociación con lift > min_lift."""
    if not transacciones:
        return pd.DataFrame(), {"itemsets_frecuentes": 0, "reglas_brutas": 0, "reglas_lift_gt_1": 0}

    df_bin = _codificar_canastas(transacciones)

    if algoritmo == "fpgrowth":
        itemsets = fpgrowth(df_bin, min_support=min_soporte, use_colnames=True, max_len=max_len_itemset)
    elif algoritmo == "apriori":
        itemsets = apriori(df_bin, min_support=min_soporte, use_colnames=True, max_len=max_len_itemset)
    else:
        raise ValueError(f"Algoritmo no soportado: {algoritmo}")

    if itemsets.empty:
        return pd.DataFrame(), {"itemsets_frecuentes": 0, "reglas_brutas": 0, "reglas_lift_gt_1": 0}

    # Filtrar itemsets de longitud >= 2 antes de generar reglas
    if (itemsets["itemsets"].map(len) < 2).all():
        return pd.DataFrame(), {
            "itemsets_frecuentes": int(len(itemsets)),
            "reglas_brutas": 0,
            "reglas_lift_gt_1": 0,
        }

    reglas_brutas = association_rules(itemsets, metric="confidence", min_threshold=min_confianza)
    n_brutas = int(len(reglas_brutas))
    if reglas_brutas.empty:
        return pd.DataFrame(), {
            "itemsets_frecuentes": int(len(itemsets)),
            "reglas_brutas": 0,
            "reglas_lift_gt_1": 0,
        }

    # Descartar estrictamente reglas con lift <= 1 (o <= min_lift)
    reglas = reglas_brutas[reglas_brutas["lift"] > min_lift].copy()
    if reglas.empty:
        return pd.DataFrame(), {
            "itemsets_frecuentes": int(len(itemsets)),
            "reglas_brutas": n_brutas,
            "reglas_lift_gt_1": 0,
        }

    reglas["antecedentes"] = reglas["antecedents"].apply(lambda s: sorted(list(s)))
    reglas["consecuentes"] = reglas["consequents"].apply(lambda s: sorted(list(s)))
    reglas = reglas.sort_values(["lift", "confidence", "support"], ascending=False).reset_index(drop=True)

    conteos = {
        "itemsets_frecuentes": int(len(itemsets)),
        "reglas_brutas": n_brutas,
        "reglas_lift_gt_1": int(len(reglas)),
    }
    return reglas, conteos


# ---------------------------------------------------------------------------
# 5. Motor de recomendación y evaluación temporal @K vs. línea base
# ---------------------------------------------------------------------------


def calcular_mas_vendidos(transacciones: list[list[str]]) -> list[dict[str, Any]]:
    """Ranking de productos más vendidos (frecuencia de aparición en canastas de entrenamiento)."""
    conteo: dict[str, int] = {}
    total = max(len(transacciones), 1)
    for canasta in transacciones:
        for item in set(canasta):
            conteo[item] = conteo.get(item, 0) + 1
    ordenado = sorted(conteo.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        {"item": item, "frecuencia_canastas": freq, "soporte": round(freq / total, 6)}
        for item, freq in ordenado
    ]


def recomendar_desde_reglas(
    reglas_df: pd.DataFrame,
    producto: str,
    top_k: int = 5,
    solo_items_permitidos: set[str] | None = None,
    fallback_mas_vendidos: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Devuelve hasta top_k productos relacionados para un producto dado según las reglas minadas.

    Prioriza reglas de antecedente directo ({producto} -> consecuente) ordenadas por lift y confianza.
    Si se proporciona `fallback_mas_vendidos` (calculado solo sobre entrenamiento), completa hasta
    `top_k` únicamente los espacios restantes cuando el producto tiene menos de `top_k` reglas.
    """
    prod_low = producto.strip().lower()
    candidatos: dict[str, dict[str, Any]] = {}

    if reglas_df is not None and not reglas_df.empty:
        for _, fila in reglas_df.iterrows():
            ants = fila["antecedentes"]
            cons = fila["consecuentes"]
            ants_low = [a.lower() for a in ants]
            if prod_low not in ants_low:
                continue

            es_directa = len(ants) == 1
            lift = float(fila["lift"])
            conf = float(fila["confidence"])
            sop = float(fila["support"])
            # Puntaje: prioriza reglas de antecedente exacto y alto lift * confianza
            puntaje = (2.0 if es_directa else 1.0) * lift * conf

            for c in cons:
                if c.lower() == prod_low:
                    continue
                if solo_items_permitidos is not None and c not in solo_items_permitidos:
                    continue
                actual = candidatos.get(c)
                if actual is None or puntaje > actual["_puntaje"]:
                    candidatos[c] = {
                        "producto": c,
                        "soporte": round(sop, 6),
                        "confianza": round(conf, 6),
                        "lift": round(lift, 6),
                        "antecedentes": ants,
                        "origen": "regla_asociacion",
                        "_puntaje": puntaje,
                    }

    ordenados = sorted(
        candidatos.values(),
        key=lambda r: (-r["_puntaje"], -r["lift"], -r["confianza"], r["producto"]),
    )[:top_k]
    for r in ordenados:
        r.pop("_puntaje", None)

    if fallback_mas_vendidos and len(ordenados) < top_k:
        ya_incluidos = {r["producto"].lower() for r in ordenados} | {prod_low}
        for item in fallback_mas_vendidos:
            if len(ordenados) >= top_k:
                break
            if item.lower() in ya_incluidos:
                continue
            if solo_items_permitidos is not None and item not in solo_items_permitidos:
                continue
            ordenados.append(
                {
                    "producto": item,
                    "soporte": None,
                    "confianza": None,
                    "lift": None,
                    "antecedentes": [],
                    "origen": "respaldo_mas_vendidos",
                }
            )
            ya_incluidos.add(item.lower())

    return ordenados


def _rr(recs: list[str], objetivo: set[str]) -> float:
    """Reciprocal Rank de la primera recomendación correcta en la lista ordenada."""
    for pos, item in enumerate(recs, start=1):
        if item in objetivo:
            return 1.0 / pos
    return 0.0


def evaluar_recomendador_temporal(
    reglas_train: pd.DataFrame,
    canastas_train: pd.DataFrame,
    canastas_test: pd.DataFrame,
    top_k: int = 5,
) -> dict[str, Any]:
    """Evalúa HitRate@K, Precision@K, Recall@K y MRR@K en canastas de prueba vs. línea base.

    Comparación justa K vs K:
    - El recomendador coloca primero las recomendaciones de las reglas de asociación (lift > 1)
      y, si un producto tiene menos de K reglas, completa hasta K con los más vendidos de
      entrenamiento (sin tocar datos de prueba).
    - También se reportan por transparencia las métricas usando SOLO reglas (sin respaldo).
    """
    mas_vendidos = [x["item"] for x in calcular_mas_vendidos(canastas_train["items"].tolist())]
    multi_test = canastas_test[canastas_test["items"].map(len) >= 2]

    consultas = 0
    consultas_con_regla = 0
    hits_hibrido = 0
    hits_solo_reglas = 0
    hits_reglas_cobertura = 0
    hits_base = 0
    prec_hibrido_sum = 0.0
    rec_hibrido_sum = 0.0
    prec_solo_reglas_sum = 0.0
    prec_base_sum = 0.0
    rec_base_sum = 0.0
    mrr_hibrido_sum = 0.0
    mrr_solo_reglas_sum = 0.0
    mrr_base_sum = 0.0

    cache_hibrido: dict[str, list[str]] = {}
    cache_solo: dict[str, list[str]] = {}

    for items in multi_test["items"]:
        conjunto = set(items)
        for semilla in items:
            objetivo = conjunto - {semilla}
            if not objetivo:
                continue
            consultas += 1

            if semilla not in cache_solo:
                cache_solo[semilla] = [
                    r["producto"] for r in recomendar_desde_reglas(reglas_train, semilla, top_k=top_k)
                ]
                cache_hibrido[semilla] = [
                    r["producto"]
                    for r in recomendar_desde_reglas(
                        reglas_train,
                        semilla,
                        top_k=top_k,
                        fallback_mas_vendidos=mas_vendidos,
                    )
                ]

            recs_solo = cache_solo[semilla]
            recs_hib = cache_hibrido[semilla]
            recs_base = [m for m in mas_vendidos if m != semilla][:top_k]

            aciertos_hib = len(set(recs_hib) & objetivo)
            aciertos_solo = len(set(recs_solo) & objetivo)
            aciertos_base = len(set(recs_base) & objetivo)

            if recs_solo:
                consultas_con_regla += 1
                if aciertos_solo > 0:
                    hits_reglas_cobertura += 1
            if aciertos_hib > 0:
                hits_hibrido += 1
            if aciertos_solo > 0:
                hits_solo_reglas += 1
            if aciertos_base > 0:
                hits_base += 1

            prec_hibrido_sum += aciertos_hib / max(len(recs_hib), 1)
            rec_hibrido_sum += aciertos_hib / len(objetivo)
            prec_solo_reglas_sum += (aciertos_solo / len(recs_solo)) if recs_solo else 0.0
            prec_base_sum += aciertos_base / max(len(recs_base), 1)
            rec_base_sum += aciertos_base / len(objetivo)

            mrr_hibrido_sum += _rr(recs_hib, objetivo)
            mrr_solo_reglas_sum += _rr(recs_solo, objetivo)
            mrr_base_sum += _rr(recs_base, objetivo)

    denom = max(consultas, 1)
    hit_hib = hits_hibrido / denom
    hit_solo = hits_solo_reglas / denom
    hit_base = hits_base / denom
    hit_cobertura = hits_reglas_cobertura / max(consultas_con_regla, 1)

    mejora_abs = hit_hib - hit_base
    mejora_rel_pct = ((hit_hib - hit_base) / hit_base * 100.0) if hit_base > 0 else (100.0 if hit_hib > 0 else 0.0)

    prec_hib = prec_hibrido_sum / denom
    prec_solo = prec_solo_reglas_sum / denom
    prec_base = prec_base_sum / denom
    mrr_hib = mrr_hibrido_sum / denom
    mrr_base = mrr_base_sum / denom
    mejora_mrr_pct = ((mrr_hib - mrr_base) / mrr_base * 100.0) if mrr_base > 0 else 0.0

    return {
        "k": top_k,
        "canastas_evaluadas": int(len(multi_test)),
        "consultas_evaluadas": int(consultas),
        "consultas_cubiertas_por_reglas": int(consultas_con_regla),
        "cobertura_reglas_pct": round(consultas_con_regla / denom * 100.0, 2),
        "hit_rate_reglas": round(hit_hib, 4),
        "hit_rate_solo_reglas": round(hit_solo, 4),
        "hit_rate_reglas_en_cubiertas": round(hit_cobertura, 4),
        "precision_reglas": round(prec_hib, 4),
        "precision_solo_reglas": round(prec_solo, 4),
        "recall_reglas": round(rec_hibrido_sum / denom, 4),
        "mrr_reglas": round(mrr_hib, 4),
        "hit_rate_linea_base": round(hit_base, 4),
        "precision_linea_base": round(prec_base, 4),
        "recall_linea_base": round(rec_base_sum / denom, 4),
        "mrr_linea_base": round(mrr_base, 4),
        "mejora_absoluta_hit_rate": round(mejora_abs, 4),
        "mejora_relativa_hit_rate_pct": round(mejora_rel_pct, 2),
        "mejora_relativa_mrr_pct": round(mejora_mrr_pct, 2),
        "supera_linea_base": bool(hit_hib > hit_base),
        "cumple_meta_excelente_20pct": bool(mejora_rel_pct >= 20.0),
    }


def evaluar_sensibilidad(
    canastas_train: pd.DataFrame,
    canastas_test: pd.DataFrame,
    algoritmo: str = "fpgrowth",
    min_lift: float = 1.0,
    top_k: int = 5,
    soportes: tuple[float, ...] = (0.003, 0.005, 0.01, 0.02, 0.05),
    confianzas: tuple[float, ...] = (0.10, 0.20, 0.30, 0.50),
) -> list[dict[str, Any]]:
    """Evalúa la sensibilidad de soporte y confianza para justificar los umbrales elegidos."""
    trans_train = canastas_train["items"].tolist()
    filas: list[dict[str, Any]] = []
    for sop in soportes:
        for conf in confianzas:
            reglas, conteos = minar_reglas(
                trans_train,
                algoritmo=algoritmo,
                min_soporte=sop,
                min_confianza=conf,
                min_lift=min_lift,
            )
            ev = evaluar_recomendador_temporal(reglas, canastas_train, canastas_test, top_k=top_k)
            filas.append(
                {
                    "min_soporte": sop,
                    "min_confianza": conf,
                    "num_reglas": conteos["reglas_lift_gt_1"],
                    "hit_rate_reglas": ev["hit_rate_reglas"],
                    "hit_rate_linea_base": ev["hit_rate_linea_base"],
                    "mejora_relativa_pct": ev["mejora_relativa_hit_rate_pct"],
                    "precision_reglas": ev["precision_reglas"],
                }
            )
    return filas


# ---------------------------------------------------------------------------
# 6. Enriquecimiento de negocio, filtro por rol, combos y regla sorprendente
# ---------------------------------------------------------------------------


def enriquecer_reglas_con_negocio(
    reglas_df: pd.DataFrame,
    catalogo: pd.DataFrame,
    nivel_canasta: str = "producto",
) -> list[dict[str, Any]]:
    """Convierte las reglas a JSON enriquecido con receta, disponibilidad y margen."""
    if reglas_df is None or reglas_df.empty:
        return []

    col_clave = _columna_nivel(nivel_canasta)
    # Mapa clave -> lista de productos (1 a 1 en nivel producto; 1 a N en categoría/principio activo)
    por_clave: dict[str, list[dict[str, Any]]] = {}
    for _, row in catalogo.iterrows():
        clave = str(row[col_clave]).strip()
        por_clave.setdefault(clave, []).append(
            {
                "producto_id": int(row["producto_id"]),
                "nombre": str(row["nombre"]),
                "principio_activo": str(row["principio_activo"]),
                "presentacion": str(row["presentacion"]),
                "categoria": str(row["categoria"]),
                "precio_venta": round(float(row["precio_venta"]), 2),
                "costo": round(float(row["costo"]), 2),
                "margen_unitario": round(float(row["margen_unitario"]), 2),
                "margen_pct": round(float(row["margen_pct"]), 2),
                "requiere_receta": bool(row["requiere_receta"]),
                "disponible": bool(row["disponible"]),
                "existencias_totales": int(row["existencias_totales"]),
            }
        )

    reglas_json: list[dict[str, Any]] = []
    for idx, fila in reglas_df.iterrows():
        ants: list[str] = list(fila["antecedentes"])
        cons: list[str] = list(fila["consecuentes"])

        ant_ids = [p["producto_id"] for a in ants for p in por_clave.get(a, [])]
        cons_detalle = [p for c in cons for p in por_clave.get(c, [])]
        cons_ids = [p["producto_id"] for p in cons_detalle]

        # Regla estricta de negocio: si algún consecuente requiere receta o no tiene stock,
        # NO está permitida para el rol cliente.
        requiere_receta = any(p["requiere_receta"] for p in cons_detalle) if cons_detalle else True
        disponible = (
            all(any(p["disponible"] for p in por_clave.get(c, [])) for c in cons)
            if cons_detalle
            else False
        )
        permitida_cliente = (not requiere_receta) and disponible

        conviction_raw = float(fila["conviction"]) if "conviction" in fila else 1.0
        conviction = None if (np.isinf(conviction_raw) or np.isnan(conviction_raw)) else round(conviction_raw, 4)

        reglas_json.append(
            {
                "regla_id": int(idx + 1),
                "antecedentes": ants,
                "consecuentes": cons,
                "antecedentes_ids": sorted(set(ant_ids)),
                "consecuentes_ids": sorted(set(cons_ids)),
                "soporte": round(float(fila["support"]), 6),
                "confianza": round(float(fila["confidence"]), 6),
                "lift": round(float(fila["lift"]), 6),
                "conviction": conviction,
                "requiere_receta": bool(requiere_receta),
                "disponible": bool(disponible),
                "permitida_para_cliente": bool(permitida_cliente),
                "consecuentes_detalle": cons_detalle,
            }
        )
    return reglas_json


def recomendar_para_rol(
    reglas_json: list[dict[str, Any]],
    producto: str,
    rol: str = "cliente",
    n: int = 5,
) -> list[dict[str, Any]]:
    """Filtra recomendaciones por rol aplicando las reglas de negocio obligatorias.

    Para `rol == "cliente"`: excluye estrictamente productos con `requiere_receta == True`
    o `disponible == False` (0 fugas permitidas).
    """
    rol_norm = rol.strip().lower()
    prod_low = producto.strip().lower()
    candidatos: dict[str, dict[str, Any]] = {}

    for regla in reglas_json:
        ants_low = [a.lower() for a in regla["antecedentes"]]
        if prod_low not in ants_low:
            continue

        es_directa = len(regla["antecedentes"]) == 1
        puntaje = (2.0 if es_directa else 1.0) * regla["lift"] * regla["confianza"]

        for det in regla.get("consecuentes_detalle", []):
            nombre = det["nombre"]
            if nombre.lower() == prod_low:
                continue
            if rol_norm == "cliente" and (det["requiere_receta"] or not det["disponible"]):
                continue
            actual = candidatos.get(nombre)
            if actual is None or puntaje > actual["_puntaje"]:
                candidatos[nombre] = {
                    "producto_id": det["producto_id"],
                    "producto": nombre,
                    "presentacion": det["presentacion"],
                    "categoria": det["categoria"],
                    "precio_venta": det["precio_venta"],
                    "requiere_receta": det["requiere_receta"],
                    "disponible": det["disponible"],
                    "soporte": regla["soporte"],
                    "confianza": regla["confianza"],
                    "lift": regla["lift"],
                    "antecedentes": regla["antecedentes"],
                    "_puntaje": puntaje,
                }

    ordenados = sorted(
        candidatos.values(),
        key=lambda x: (-x["_puntaje"], -x["lift"], -x["confianza"], x["producto"]),
    )[:n]
    for item in ordenados:
        item.pop("_puntaje", None)
    return ordenados


def construir_indice_productos_relacionados(
    reglas_json: list[dict[str, Any]],
    catalogo: pd.DataFrame,
    top_k: int = 5,
) -> dict[str, dict[str, Any]]:
    """Construye un índice listo para consulta rápida desde la tarjeta de Marketing (TypeScript)."""
    indice: dict[str, dict[str, Any]] = {}
    for nombre in sorted(catalogo["nombre"].astype(str).unique()):
        todos = recomendar_para_rol(reglas_json, nombre, rol="gerente", n=top_k)
        cliente = recomendar_para_rol(reglas_json, nombre, rol="cliente", n=top_k)
        if todos or cliente:
            indice[nombre] = {
                "todos": todos,
                "cliente_seguro": cliente,
            }
    return indice


def proponer_combos_y_acomodo(
    reglas_json: list[dict[str, Any]],
    catalogo: pd.DataFrame,
    min_combos: int = 3,
    descuento_combo_pct: float = 10.0,
) -> list[dict[str, Any]]:
    """Genera al menos `min_combos` propuestas dinámicas de combo o acomodo en anaquel.

    Solo usa productos sin receta y con disponibilidad actual, justificados con lift y margen.
    """
    por_nombre = {str(r["nombre"]): r for _, r in catalogo.iterrows()}
    pares_vistos: set[tuple[str, ...]] = set()
    combos: list[dict[str, Any]] = []

    # Ordenar por combinación de lift y margen combinado
    candidatas = [
        r for r in reglas_json
        if r["permitida_para_cliente"]
        and len(r["antecedentes"]) == 1
        and len(r["consecuentes"]) == 1
    ]

    for r in candidatas:
        a = r["antecedentes"][0]
        b = r["consecuentes"][0]
        if a not in por_nombre or b not in por_nombre:
            continue
        pa, pb = por_nombre[a], por_nombre[b]
        # Ningún producto del combo puede requerir receta ni estar sin stock
        if bool(pa["requiere_receta"]) or bool(pb["requiere_receta"]):
            continue
        if not bool(pa["disponible"]) or not bool(pb["disponible"]):
            continue

        llave = tuple(sorted((a, b)))
        if llave in pares_vistos:
            continue
        pares_vistos.add(llave)

        precio_sum = float(pa["precio_venta"]) + float(pb["precio_venta"])
        costo_sum = float(pa["costo"]) + float(pb["costo"])
        margen_bruto = precio_sum - costo_sum
        margen_bruto_pct = (margen_bruto / precio_sum * 100.0) if precio_sum > 0 else 0.0

        # Ajustar descuento para garantizar un margen neto saludable (>= 25% si es posible)
        desc_aplicado = min(descuento_combo_pct, max(5.0, round(margen_bruto_pct * 0.25, 1)))
        precio_combo = round(precio_sum * (1.0 - desc_aplicado / 100.0), 2)
        margen_combo = round(precio_combo - costo_sum, 2)
        margen_combo_pct = round((margen_combo / precio_combo * 100.0) if precio_combo > 0 else 0.0, 2)

        misma_cat = str(pa["categoria"]) == str(pb["categoria"])
        tipo_accion = (
            "Combo promocional en mostrador"
            if misma_cat
            else "Acomodo cruzado en anaquel (cross-merchandising) + combo"
        )
        justificacion = (
            f"Asociación con lift={r['lift']:.2f} (se compran juntos {r['lift']:.2f}x más que por azar), "
            f"confianza={r['confianza']*100:.1f}% y soporte={r['soporte']*100:.2f}%. "
            f"Margen conjunto base de Q{margen_bruto:.2f} ({margen_bruto_pct:.1f}%), permitiendo un "
            f"descuento de {desc_aplicado:.1f}% conservando Q{margen_combo:.2f} ({margen_combo_pct:.1f}%) de margen. "
            f"Ambos productos son de venta libre y tienen existencias actuales."
        )

        combos.append(
            {
                "combo_id": len(combos) + 1,
                "productos": [a, b],
                "categorias": [str(pa["categoria"]), str(pb["categoria"])],
                "tipo_accion": tipo_accion,
                "soporte": r["soporte"],
                "confianza": r["confianza"],
                "lift": r["lift"],
                "precio_individual_total_q": round(precio_sum, 2),
                "costo_total_q": round(costo_sum, 2),
                "margen_base_q": round(margen_bruto, 2),
                "margen_base_pct": round(margen_bruto_pct, 2),
                "descuento_sugerido_pct": round(desc_aplicado, 1),
                "precio_combo_sugerido_q": precio_combo,
                "margen_combo_q": margen_combo,
                "margen_combo_pct": margen_combo_pct,
                "requiere_receta": False,
                "disponible": True,
                "justificacion": justificacion,
            }
        )

    # Ordenar por lift * margen_base_q y garantizar al menos min_combos si hay reglas suficientes
    combos.sort(key=lambda c: -(c["lift"] * max(c["margen_base_q"], 1.0)))
    for i, c in enumerate(combos, start=1):
        c["combo_id"] = i
    return combos[: max(min_combos, min(len(combos), 5))]


def explicar_regla_sorprendente(
    reglas_json: list[dict[str, Any]],
    datos: dict[str, pd.DataFrame],
    catalogo: pd.DataFrame,
) -> dict[str, Any] | None:
    """Identifica automáticamente al menos una regla llamativa/sorprendente y la explica con datos.

    Prioriza reglas de alto lift entre categorías distintas o asociadas a una promoción/brote.
    """
    if not reglas_json:
        return None

    por_nombre = {str(r["nombre"]): r for _, r in catalogo.iterrows()}
    reglas_1a1 = [
        r for r in reglas_json
        if len(r["antecedentes"]) == 1 and len(r["consecuentes"]) == 1
    ]
    if not reglas_1a1:
        reglas_1a1 = reglas_json

    # 1) Priorizar regla vinculada a una promoción o quiebre; 2) regla entre categorías distintas; 3) mayor lift
    promos = datos.get("promocion", pd.DataFrame())
    ids_en_promo: set[int] = set()
    cats_en_promo: set[str] = set()
    if promos is not None and not promos.empty:
        ids_en_promo = {int(x) for x in promos["producto_id"].dropna().tolist()}
        cats_en_promo = {str(x) for x in promos["categoria"].dropna().tolist()}

    con_promo = []
    cruzadas = []
    for r in reglas_1a1:
        a, b = r["antecedentes"][0], r["consecuentes"][0]
        if a in por_nombre and b in por_nombre:
            cat_a = str(por_nombre[a]["categoria"])
            cat_b = str(por_nombre[b]["categoria"])
            ida = int(por_nombre[a]["producto_id"])
            idb = int(por_nombre[b]["producto_id"])
            if cat_a != cat_b:
                cruzadas.append((r, cat_a, cat_b))
            if ida in ids_en_promo or idb in ids_en_promo or cat_a in cats_en_promo or cat_b in cats_en_promo:
                con_promo.append((r, cat_a, cat_b))

    if cruzadas:
        cruzadas.sort(key=lambda t: (-t[0]["lift"], -t[0]["soporte"]))
        elegida, cat_a, cat_b = cruzadas[0]
        tipo_sorpresa = "co-compra_entre_categorias_distintas"
    elif con_promo:
        con_promo.sort(key=lambda t: (-t[0]["lift"], -t[0]["soporte"]))
        elegida, cat_a, cat_b = con_promo[0]
        tipo_sorpresa = "asociacion_vinculada_a_promocion"
    else:
        elegida = max(reglas_1a1, key=lambda r: (r["lift"], r["confianza"]))
        a0, b0 = elegida["antecedentes"][0], elegida["consecuentes"][0]
        cat_a = str(por_nombre[a0]["categoria"]) if a0 in por_nombre else "desconocida"
        cat_b = str(por_nombre[b0]["categoria"]) if b0 in por_nombre else "desconocida"
        tipo_sorpresa = "asociacion_de_muy_alto_lift"

    a = elegida["antecedentes"][0]
    b = elegida["consecuentes"][0]
    id_a = int(por_nombre[a]["producto_id"]) if a in por_nombre else None
    id_b = int(por_nombre[b]["producto_id"]) if b in por_nombre else None

    # Cruzar con ventas, promociones y reportes epidemiológicos para explicar la causa con evidencia
    evidencia: list[str] = []
    promos = datos.get("promocion", pd.DataFrame())
    if promos is not None and not promos.empty and (id_a is not None or id_b is not None):
        p_match = promos[
            promos["producto_id"].isin([x for x in (id_a, id_b) if x is not None])
            | promos["categoria"].isin([cat_a, cat_b])
        ]
        if not p_match.empty:
            for _, pr in p_match.iterrows():
                evidencia.append(
                    f"Coincide con la promoción '{pr['nombre']}' ({pr['descuento_pct']}% de descuento, "
                    f"del {str(pr['fecha_inicio'])[:10]} al {str(pr['fecha_fin'])[:10]})."
                )

    # Analizar concentración mensual/estacional de la co-compra
    det = datos["detalle_venta"][["venta_id", "producto_id"]].drop_duplicates()
    ven = datos["venta"][["venta_id", "fecha", "sucursal_id"]].copy()
    ven["fecha"] = pd.to_datetime(ven["fecha"])
    if id_a is not None and id_b is not None:
        va = set(det[det["producto_id"] == id_a]["venta_id"])
        vb = set(det[det["producto_id"] == id_b]["venta_id"])
        juntos_ids = va & vb
        if juntos_ids:
            vj = ven[ven["venta_id"].isin(juntos_ids)].copy()
            vj["mes"] = vj["fecha"].dt.to_period("M").astype(str)
            por_mes = vj.groupby("mes").size().sort_values(ascending=False)
            mes_pico = str(por_mes.index[0])
            cant_pico = int(por_mes.iloc[0])
            pct_pico = cant_pico / len(vj) * 100.0
            evidencia.append(
                f"Se registraron {len(vj)} ventas conjuntas en total; el mes con mayor concentración "
                f"fue {mes_pico} con {cant_pico} ventas ({pct_pico:.1f}% del total)."
            )

            # Verificar si coincide con pico epidemiológico respiratorio
            epi = datos.get("reporte_epidemiologico", pd.DataFrame())
            suc = datos.get("sucursal", pd.DataFrame())
            if epi is not None and not epi.empty and suc is not None and not suc.empty:
                epi_c = epi.copy()
                epi_c["mes"] = pd.to_datetime(epi_c["semana_inicio"]).dt.to_period("M").astype(str)
                casos_mes = epi_c.groupby("mes")["casos_ira"].sum()
                if mes_pico in casos_mes.index and casos_mes[mes_pico] > casos_mes.mean() * 1.3:
                    evidencia.append(
                        f"En {mes_pico} los casos de infecciones respiratorias (IRA) alcanzaron "
                        f"{int(casos_mes[mes_pico])} frente a un promedio mensual de {casos_mes.mean():.0f}, "
                        "explicando el repunte conjunto por un brote estacional."
                    )

    if tipo_sorpresa == "co-compra_entre_categorias_distintas":
        explicacion = (
            f"Aunque '{a}' (categoría {cat_a}) y '{b}' (categoría {cat_b}) pertenecen a categorías "
            f"distintas del catálogo, muestran un lift de {elegida['lift']:.2f} y confianza de "
            f"{elegida['confianza']*100:.1f}%. Esto indica compra complementaria por ocasión de uso "
            "(mismo episodio del cliente) más que sustitución dentro de la misma categoría."
        )
    else:
        explicacion = (
            f"La regla '{a}' → '{b}' destaca con un lift de {elegida['lift']:.2f} y confianza de "
            f"{elegida['confianza']*100:.1f}%, muy por encima de la probabilidad independiente."
        )

    if evidencia:
        explicacion = explicacion + " Evidencia en datos: " + " ".join(evidencia)

    return {
        "antecedentes": elegida["antecedentes"],
        "consecuentes": elegida["consecuentes"],
        "categorias": [cat_a, cat_b],
        "soporte": elegida["soporte"],
        "confianza": elegida["confianza"],
        "lift": elegida["lift"],
        "tipo": tipo_sorpresa,
        "explicacion": explicacion,
        "evidencia_tablas": evidencia,
    }


# ---------------------------------------------------------------------------
# 7. Pipeline completo y exportación de artefactos JSON
# ---------------------------------------------------------------------------


def ejecutar_pipeline(
    datos: dict[str, pd.DataFrame],
    config: Config | None = None,
    guardar_artefactos: bool = True,
) -> dict[str, Any]:
    """Ejecuta el Módulo 12 completo y exporta models/reglas/{reglas.json, metrics.json}."""
    cfg = config or Config.desde_entorno()
    cfg.validar()

    catalogo = construir_catalogo_productos(datos)
    canastas = preparar_transacciones(datos, nivel_canasta=cfg.nivel_canasta)
    train, test, corte = dividir_temporal(
        canastas,
        semanas_prueba=cfg.semanas_prueba,
        fecha_corte=cfg.fecha_corte,
    )

    # 1. Minar reglas SOLO sobre entrenamiento para la evaluación temporal (cero fuga de futuro)
    reglas_train_df, conteos_train = minar_reglas(
        train["items"].tolist(),
        algoritmo=cfg.algoritmo,
        min_soporte=cfg.min_soporte,
        min_confianza=cfg.min_confianza,
        min_lift=cfg.min_lift,
        max_len_itemset=cfg.max_len_itemset,
    )
    eval_temporal = evaluar_recomendador_temporal(
        reglas_train_df,
        train,
        test,
        top_k=cfg.top_k,
    )
    sensibilidad = evaluar_sensibilidad(
        train,
        test,
        algoritmo=cfg.algoritmo,
        min_lift=cfg.min_lift,
        top_k=cfg.top_k,
    )
    top_mas_vendidos = calcular_mas_vendidos(train["items"].tolist())[:10]

    # 2. Minar reglas finales sobre todo el historial disponible para producción en Marketing
    # (con los mismos parámetros validados temporalmente)
    reglas_full_df, conteos_full = minar_reglas(
        canastas["items"].tolist(),
        algoritmo=cfg.algoritmo,
        min_soporte=cfg.min_soporte,
        min_confianza=cfg.min_confianza,
        min_lift=cfg.min_lift,
        max_len_itemset=cfg.max_len_itemset,
    )
    reglas_json = enriquecer_reglas_con_negocio(reglas_full_df, catalogo, nivel_canasta=cfg.nivel_canasta)
    indice_relacionados = construir_indice_productos_relacionados(reglas_json, catalogo, top_k=cfg.top_k)
    combos = proponer_combos_y_acomodo(
        reglas_json,
        catalogo,
        min_combos=cfg.min_combos,
        descuento_combo_pct=cfg.descuento_combo_pct,
    )
    regla_sorp = explicar_regla_sorprendente(reglas_json, datos, catalogo)

    fecha_gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fecha_corte_str = corte.strftime("%Y-%m-%d")

    resumen_canastas = {
        "total_canastas": int(len(canastas)),
        "canastas_entrenamiento": int(len(train)),
        "canastas_prueba": int(len(test)),
        "canastas_multielemento_total": int((canastas["items"].map(len) >= 2).sum()),
        "canastas_multielemento_prueba": int((test["items"].map(len) >= 2).sum()),
        "promedio_items_por_canasta": round(float(canastas["items"].map(len).mean()), 3),
        "items_unicos": int(len({i for items in canastas["items"] for i in items})),
        "fecha_inicio_datos": canastas["fecha"].min().strftime("%Y-%m-%d"),
        "fecha_fin_datos": canastas["fecha"].max().strftime("%Y-%m-%d"),
    }

    lifts = [r["lift"] for r in reglas_json]
    reglas_cliente = [r for r in reglas_json if r["permitida_para_cliente"]]

    artefacto_reglas = {
        "version_formato": 1,
        "fecha_generacion": fecha_gen,
        "fecha_corte": fecha_corte_str,
        "algoritmo": cfg.algoritmo,
        "nivel_canasta": cfg.nivel_canasta,
        "parametros": asdict(cfg),
        "aviso": AVISO_NEGOCIO,
        "reglas_negocio": {
            "cliente_excluye_receta": True,
            "cliente_excluye_sin_disponibilidad": True,
            "no_sustituye_medicina": True,
        },
        "reglas": reglas_json,
        "productos_relacionados_index": indice_relacionados,
        "combos_propuestos": combos,
        "regla_sorprendente": regla_sorp,
    }

    artefacto_metrics = {
        "version_formato": 1,
        "archivo_reglas": "reglas.json",
        "fecha_generacion": fecha_gen,
        "fecha_corte": fecha_corte_str,
        "algoritmo": cfg.algoritmo,
        "nivel_canasta": cfg.nivel_canasta,
        "justificacion_nivel": (
            "Se eligió el nivel 'producto' porque la herramienta productos_relacionados(producto, n=5) "
            "de Marketing, las decisiones de combos con margen exacto y el filtro de receta/existencias "
            "operan directamente a nivel de producto comercial."
        ),
        "parametros": asdict(cfg),
        "resumen_canastas": resumen_canastas,
        "reglas_minadas": {
            "entrenamiento": conteos_train,
            "produccion": conteos_full,
            "total_exportadas": len(reglas_json),
            "permitidas_para_cliente": len(reglas_cliente),
            "excluidas_para_cliente": len(reglas_json) - len(reglas_cliente),
            "lift_maximo": round(max(lifts), 4) if lifts else 0.0,
            "lift_promedio": round(float(np.mean(lifts)), 4) if lifts else 0.0,
        },
        "evaluacion_temporal": eval_temporal,
        "top_mas_vendidos_entrenamiento": top_mas_vendidos,
        "sensibilidad_parametros": sensibilidad,
        "combos_propuestos": combos,
        "regla_sorprendente": regla_sorp,
    }

    if guardar_artefactos:
        out_dir = Path(cfg.directorio_salida)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "reglas.json").write_text(
            json.dumps(artefacto_reglas, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (out_dir / "metrics.json").write_text(
            json.dumps(artefacto_metrics, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return {
        "reglas": artefacto_reglas,
        "metrics": artefacto_metrics,
        "reglas_train_df": reglas_train_df,
        "reglas_full_df": reglas_full_df,
        "catalogo": catalogo,
    }


def main() -> None:
    db_url = os.environ.get("DB_URL", "").strip()
    if not db_url:
        raise SystemExit(
            "Defina la variable de entorno DB_URL, por ejemplo:\n"
            "  DB_URL=postgresql+psycopg://robotin_gerente:clave@localhost:5433/farmacia"
        )
    cfg = Config.desde_entorno()
    datos = cargar_datos(db_url)
    resultado = ejecutar_pipeline(datos, cfg, guardar_artefactos=True)
    ev = resultado["metrics"]["evaluacion_temporal"]
    print(
        f"Reglas exportadas en {cfg.directorio_salida}/ | "
        f"algoritmo={cfg.algoritmo} | reglas={len(resultado['reglas']['reglas'])} | "
        f"HitRate@{ev['k']}: reglas={ev['hit_rate_reglas']:.4f} vs base={ev['hit_rate_linea_base']:.4f} "
        f"({ev['mejora_relativa_hit_rate_pct']:+.2f}%) | "
        f"combos={len(resultado['reglas']['combos_propuestos'])}"
    )


if __name__ == "__main__":
    main()
