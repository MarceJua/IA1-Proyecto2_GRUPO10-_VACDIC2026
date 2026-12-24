"""Clasificador de abandono: etiqueta, variables, validación temporal, umbral y ONNX.

Uso:  DB_URL=postgresql+psycopg://usuario:clave@host:puerto/farmacia python -m fase2.abandono.abandono
Todos los parámetros se leen de variables de entorno (ver Config).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from skl2onnx import convert_sklearn, update_registered_converter
from skl2onnx.algebra.onnx_ops import OnnxDiv, OnnxReduceL2, OnnxSub, OnnxUnsqueeze
from skl2onnx.common.data_types import FloatTensorType
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.cluster import KMeans
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score, silhouette_score)
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier
from sklearn.utils.class_weight import compute_sample_weight

SEMILLA = 42
MODELOS = ("logistica", "arbol", "bosque", "gradient_boosting")


@dataclass
class Config:
    horizonte_dias: int = 60
    cortes_entrenamiento: list[str] = field(default_factory=list)  # vacío = automáticos
    corte_prueba: str = ""                  # vacío = el más reciente con etiqueta conocida
    paso_cortes_dias: int = 30
    historia_minima_dias: int = 90
    modelo: str = "auto"                    # auto | logistica | arbol | bosque | gradient_boosting
    umbral: float | None = None             # None = el de menor costo en validación
    dias_linea_base: int = 45
    costo_campana: float = 15.0             # Q por cliente contactado
    tasa_retencion: float = 0.30            # fracción de abandonos que la campaña evita
    directorio_salida: str = "models/abandono"

    @classmethod
    def desde_entorno(cls) -> "Config":
        c, e = cls(), os.environ
        for nombre, tipo in [("horizonte_dias", int), ("paso_cortes_dias", int),
                             ("historia_minima_dias", int), ("modelo", str), ("umbral", float),
                             ("dias_linea_base", int), ("costo_campana", float),
                             ("tasa_retencion", float), ("corte_prueba", str),
                             ("directorio_salida", str)]:
            if e.get(nombre.upper()):
                setattr(c, nombre, tipo(e[nombre.upper()]))
        if e.get("CORTES_ENTRENAMIENTO"):
            c.cortes_entrenamiento = [s.strip() for s in e["CORTES_ENTRENAMIENTO"].split(",")]
        return c


# ---------------------------------------------------------------- datos

def cargar_datos(db_url: str) -> dict[str, pd.DataFrame]:
    import sqlalchemy as sa

    motor = sa.create_engine(db_url)
    consultas = {
        "venta": "SELECT venta_id, fecha, sucursal_id, cliente_id, total FROM farmacia.venta",
        "detalle": "SELECT venta_id, producto_id, cantidad, precio_unitario, descuento "
                   "FROM farmacia.detalle_venta",
        "producto": "SELECT producto_id, categoria, costo, requiere_receta FROM farmacia.producto",
        "cliente": "SELECT cliente_id, nombre, afiliado_lealtad FROM farmacia.cliente",
    }
    with motor.connect() as con:
        return {k: pd.read_sql(sa.text(q), con) for k, q in consultas.items()}


def preparar_lineas(d: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Una fila por línea de venta identificada, con categoría y margen."""
    v = d["venta"].dropna(subset=["cliente_id"]).copy()
    v["cliente_id"] = v["cliente_id"].astype(int)
    v["fecha"] = pd.to_datetime(v["fecha"])
    x = d["detalle"].merge(v, on="venta_id").merge(d["producto"], on="producto_id")
    for c in ("cantidad", "precio_unitario", "descuento", "costo", "total"):
        x[c] = x[c].astype(float)
    x["margen"] = x["cantidad"] * (x["precio_unitario"] * (1 - x["descuento"] / 100) - x["costo"])
    return x


def variables(lineas: pd.DataFrame, clientes: pd.DataFrame, corte: pd.Timestamp,
              sucursales: list[int]) -> pd.DataFrame:
    """Variables por cliente usando SOLO ventas anteriores a la fecha de corte."""
    h = lineas[lineas["fecha"] < corte]
    ventas = h.drop_duplicates("venta_id").sort_values("fecha")
    g = ventas.groupby("cliente_id")

    def en_ventana(desde: int, hasta: int = 0) -> pd.DataFrame:
        m = (ventas["fecha"] >= corte - pd.Timedelta(days=desde)) & \
            (ventas["fecha"] < corte - pd.Timedelta(days=hasta))
        return ventas[m].groupby("cliente_id")

    f = pd.DataFrame(index=pd.Index(sorted(ventas["cliente_id"].unique()), name="cliente_id"))
    f["recencia_dias"] = (corte - g["fecha"].max()).dt.total_seconds() / 86400
    f["antiguedad_dias"] = (corte - g["fecha"].min()).dt.total_seconds() / 86400
    f["frecuencia"] = g.size()
    f["monto_total"] = g["total"].sum()
    f["ticket_promedio"] = g["total"].mean()
    f["compras_90d"] = en_ventana(90).size()
    f["monto_90d"] = en_ventana(90)["total"].sum()
    f["tendencia_90d"] = en_ventana(45).size().reindex(f.index, fill_value=0) - \
        en_ventana(90, 45).size().reindex(f.index, fill_value=0)
    f["intervalo_medio_dias"] = (f["antiguedad_dias"] - f["recencia_dias"]) / \
        (f["frecuencia"] - 1).clip(lower=1)
    f["recencia_sobre_intervalo"] = f["recencia_dias"] / f["intervalo_medio_dias"].clip(lower=1)

    gl = h.groupby("cliente_id")
    f["num_categorias"] = gl["categoria"].nunique()
    por_categoria = h.groupby(["cliente_id", "categoria"]).size()
    f["concentracion_categoria"] = por_categoria.groupby("cliente_id").max() / gl.size()
    f["proporcion_receta"] = gl["requiere_receta"].mean().astype(float)
    f["proporcion_promocion"] = (h["descuento"] > 0).groupby(h["cliente_id"]).mean()

    habitual = ventas.groupby(["cliente_id", "sucursal_id"]).size().unstack(fill_value=0)
    f["proporcion_sucursal_habitual"] = habitual.max(axis=1) / habitual.sum(axis=1)
    principal = habitual.idxmax(axis=1)
    for s in sucursales:
        f[f"sucursal_habitual_{s}"] = (principal.reindex(f.index) == s).astype(float)

    afiliado = clientes.set_index("cliente_id")["afiliado_lealtad"]
    f["afiliado_lealtad"] = afiliado.reindex(f.index).fillna(False).astype(float)
    return f.fillna(0.0).astype(float)


def etiqueta(lineas: pd.DataFrame, ids: pd.Index, corte: pd.Timestamp, horizonte: int) -> pd.Series:
    """1 = no compró en los `horizonte` días siguientes al corte."""
    m = (lineas["fecha"] >= corte) & (lineas["fecha"] < corte + pd.Timedelta(days=horizonte))
    return pd.Series((~ids.isin(lineas.loc[m, "cliente_id"])).astype(int), index=ids)


def elegir_cortes(lineas: pd.DataFrame, cfg: Config):
    """Devuelve (cortes de entrenamiento, corte de validación, corte de prueba)."""
    h = pd.Timedelta(days=cfg.horizonte_dias)
    inicio, fin = lineas["fecha"].min().normalize(), lineas["fecha"].max().normalize()
    ultimo = fin + pd.Timedelta(days=1) - h
    prueba = pd.Timestamp(cfg.corte_prueba) if cfg.corte_prueba else ultimo
    if prueba > ultimo:
        raise ValueError(f"La etiqueta del corte {prueba.date()} todavía no se conoce")
    if cfg.cortes_entrenamiento:
        cortes = sorted(pd.Timestamp(c) for c in cfg.cortes_entrenamiento)
    else:
        cortes, c = [], prueba - h
        while c >= inicio + pd.Timedelta(days=cfg.historia_minima_dias):
            cortes.append(c)
            c -= pd.Timedelta(days=cfg.paso_cortes_dias)
        cortes.sort()
    # La ventana de la etiqueta de entrenamiento no puede pisar la de prueba.
    if any(c + h > prueba for c in cortes):
        raise ValueError("Hay cortes de entrenamiento cuya etiqueta alcanza el periodo de prueba")
    if len(cortes) < 2 or cortes[0] + h > cortes[-1]:
        raise ValueError("Historia insuficiente para validar en el tiempo")
    return cortes, cortes[-1], prueba


def conjunto(lineas, clientes, cortes, horizonte, sucursales):
    xs, ys = [], []
    for c in cortes:
        x = variables(lineas, clientes, c, sucursales)
        xs.append(x)
        ys.append(etiqueta(lineas, x.index, c, horizonte))
    return pd.concat(xs), pd.concat(ys)


# ---------------------------------------------------------------- modelos

def elegir_k(x: np.ndarray) -> int:
    z = StandardScaler().fit_transform(x)
    puntajes = {k: silhouette_score(z, KMeans(k, n_init=10, random_state=SEMILLA).fit_predict(z))
                for k in range(2, 7)}
    return max(puntajes, key=puntajes.get)


class DistanciaSegmentos(BaseEstimator, TransformerMixin):
    """Segmento K-means como distancias a cada centroide, con su propio escalado.

    Es una clase propia porque el conversor de skl2onnx para KMeans entrega la etiqueta
    como primera salida y eso rompe la concatenación dentro de FeatureUnion.
    """

    def __init__(self, n_clusters: int = 3):
        self.n_clusters = n_clusters

    def fit(self, x, y=None):
        self.escala_ = StandardScaler().fit(x)
        self.kmeans_ = KMeans(self.n_clusters, n_init=10, random_state=SEMILLA)
        self.kmeans_.fit(self.escala_.transform(x))
        return self

    def transform(self, x):
        return self.kmeans_.transform(self.escala_.transform(x))

    def predict(self, x):
        return self.transform(x).argmin(axis=1)


def _forma_distancias(operator):
    filas = operator.inputs[0].type.shape[0]
    operator.outputs[0].type = FloatTensorType([filas, operator.raw_operator.n_clusters])


def _convertir_distancias(scope, operator, container):
    op, modelo = container.target_opset, operator.raw_operator
    media = modelo.escala_.mean_.astype(np.float32)[np.newaxis]
    desviacion = modelo.escala_.scale_.astype(np.float32)[np.newaxis]
    centros = modelo.kmeans_.cluster_centers_.astype(np.float32)[np.newaxis]
    z = OnnxDiv(OnnxSub(operator.inputs[0], media, op_version=op), desviacion, op_version=op)
    resta = OnnxSub(OnnxUnsqueeze(z, np.array([1], dtype=np.int64), op_version=op), centros,
                    op_version=op)
    OnnxReduceL2(resta, axes=[2], keepdims=0, op_version=op,
                 output_names=operator.outputs[:1]).add_to(scope, container)


update_registered_converter(DistanciaSegmentos, "DistanciaSegmentos",
                            _forma_distancias, _convertir_distancias)


def construir(nombre: str, k: int) -> Pipeline:
    """Variables + distancias a los k centroides (segmento K-means) + clasificador.

    Solo la regresión logística escala: los árboles usan los valores originales.
    """
    clasificadores = {
        "logistica": LogisticRegression(class_weight="balanced", max_iter=5000),
        "arbol": DecisionTreeClassifier(max_depth=4, min_samples_leaf=10,
                                        class_weight="balanced", random_state=SEMILLA),
        "bosque": RandomForestClassifier(n_estimators=200, min_samples_leaf=5,
                                         class_weight="balanced", random_state=SEMILLA),
        "gradient_boosting": GradientBoostingClassifier(n_estimators=100, max_depth=2,
                                                        learning_rate=0.05, random_state=SEMILLA),
    }
    pasos = [("union", FeatureUnion([("variables", "passthrough"),
                                     ("segmento", DistanciaSegmentos(k))]))]
    if nombre == "logistica":
        pasos.append(("escala", StandardScaler()))
    pasos.append(("clasificador", clasificadores[nombre]))
    return Pipeline(pasos)


def entrenar(nombre: str, x: pd.DataFrame, y: pd.Series, k: int) -> Pipeline:
    m = construir(nombre, k)
    pesos = {}
    if nombre == "gradient_boosting":  # no admite class_weight
        pesos["clasificador__sample_weight"] = compute_sample_weight("balanced", y)
    return m.fit(x.to_numpy(np.float32), y, **pesos)


def probabilidad(m: Pipeline, x: pd.DataFrame) -> np.ndarray:
    return m.predict_proba(x.to_numpy(np.float32))[:, 1]


def metricas(y, pred, puntaje) -> dict:
    return {
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y, puntaje)),
        "matriz_confusion": confusion_matrix(y, pred, labels=[0, 1]).tolist(),
    }


def tabla_umbral(y, p, margen: float, cfg: Config) -> pd.DataFrame:
    filas = []
    y = np.asarray(y)
    for u in np.round(np.arange(0.05, 0.96, 0.05), 2):
        pred = p >= u
        vp, fp = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum())
        fn = int((~pred & (y == 1)).sum())
        costo = (vp + fp) * cfg.costo_campana + fn * margen + vp * margen * (1 - cfg.tasa_retencion)
        filas.append({"umbral": float(u), "precision": vp / (vp + fp) if vp + fp else 0.0,
                      "recall": vp / (vp + fn) if vp + fn else 0.0,
                      "contactados": vp + fp, "costo_q": round(float(costo), 2)})
    return pd.DataFrame(filas)


def umbral_optimo(t: pd.DataFrame) -> float:
    """Menor costo; entre empates, el umbral central."""
    mejores = t.loc[t["costo_q"] == t["costo_q"].min(), "umbral"].to_numpy()
    return float(mejores[len(mejores) // 2])


def explicar(m: Pipeline, fila: pd.Series, referencia: pd.Series, n: int = 3) -> list[dict]:
    """Cuánto baja el riesgo si cada variable del cliente fuera la de un cliente que sí vuelve."""
    casos = pd.DataFrame([fila] * (len(fila) + 1), columns=fila.index)
    for i, col in enumerate(fila.index):
        casos.iloc[i + 1, i] = referencia[col]
    p = probabilidad(m, casos)
    aporte = pd.Series(p[0] - p[1:], index=fila.index).sort_values(ascending=False)
    return [{"variable": v, "valor": round(float(fila[v]), 2),
             "tipico_de_quien_vuelve": round(float(referencia[v]), 2),
             "aporte": round(float(a), 4)} for v, a in aporte.head(n).items() if a > 0]


def campana(perfil: pd.Series, general: pd.Series) -> str:
    """Campaña según lo que distingue al segmento del resto."""
    if perfil["proporcion_receta"] > general["proporcion_receta"] * 1.15:
        return "Recordatorio de reposición de receta con entrega a domicilio"
    if perfil["monto_total"] > general["monto_total"] * 1.15:
        return "Beneficio de lealtad exclusivo y contacto personal de la sucursal"
    if perfil["proporcion_promocion"] > general["proporcion_promocion"] * 1.15:
        return "Cupón de descuento con vigencia corta"
    return "Mensaje de regreso con descuento en su categoría habitual"


def exportar_onnx(m: Pipeline, n_variables: int, ruta: Path) -> None:
    onx = convert_sklearn(m, target_opset={"": 17, "ai.onnx.ml": 3},
                          initial_types=[("variables", FloatTensorType([None, n_variables]))],
                          options={id(m.named_steps["clasificador"]): {"zipmap": False}})
    ruta.write_bytes(onx.SerializeToString())


# ---------------------------------------------------------------- pipeline

def ejecutar(datos: dict[str, pd.DataFrame], cfg: Config) -> dict:
    lineas, clientes = preparar_lineas(datos), datos["cliente"]
    sucursales = sorted(int(s) for s in lineas["sucursal_id"].unique())
    cortes, corte_val, corte_prueba = elegir_cortes(lineas, cfg)
    h = cfg.horizonte_dias

    previos = [c for c in cortes if c + pd.Timedelta(days=h) <= corte_val]
    x_aj, y_aj = conjunto(lineas, clientes, previos, h, sucursales)
    x_val, y_val = conjunto(lineas, clientes, [corte_val], h, sucursales)
    x_tr, y_tr = conjunto(lineas, clientes, cortes, h, sucursales)
    x_te, y_te = conjunto(lineas, clientes, [corte_prueba], h, sucursales)

    # Margen que se pierde por cliente que se va: margen medio por horizonte, antes de la prueba.
    antes = lineas[lineas["fecha"] < corte_val]
    dias = max((corte_val - antes["fecha"].min()).days, 1)
    margen = float(antes.groupby("cliente_id")["margen"].sum().mean() / dias * h)

    # Modelo y umbral se eligen con la validación; la prueba solo mide.
    k = elegir_k(x_aj.to_numpy())
    validacion, tablas = {}, {}
    for nombre in MODELOS:
        p = probabilidad(entrenar(nombre, x_aj, y_aj, k), x_val)
        tablas[nombre] = tabla_umbral(y_val, p, margen, cfg)
        u = umbral_optimo(tablas[nombre])
        validacion[nombre] = {**metricas(y_val, p >= u, p), "umbral": u,
                              "costo_q": float(tablas[nombre]["costo_q"].min())}
    if cfg.modelo == "auto":
        elegido = min(MODELOS, key=lambda n: (validacion[n]["costo_q"], -validacion[n]["roc_auc"]))
    elif cfg.modelo in MODELOS:
        elegido = cfg.modelo
    else:
        raise ValueError(f"MODELO debe ser auto o uno de {MODELOS}")

    base = metricas(y_te, x_te["recencia_dias"] > cfg.dias_linea_base, x_te["recencia_dias"])
    comparacion, finales = {}, {}
    for nombre in MODELOS:
        finales[nombre] = entrenar(nombre, x_tr, y_tr, k)
        u = validacion[nombre]["umbral"]
        if nombre == elegido and cfg.umbral is not None:
            u = cfg.umbral
        p = probabilidad(finales[nombre], x_te)
        comparacion[nombre] = {**metricas(y_te, p >= u, p), "umbral": u}
    modelo, umbral = finales[elegido], comparacion[elegido]["umbral"]

    imp = permutation_importance(modelo, x_te.to_numpy(np.float32), y_te, scoring="roc_auc",
                                 n_repeats=20, random_state=SEMILLA)
    importancia = pd.Series(imp.importances_mean, index=x_te.columns).sort_values(ascending=False)

    # Puntuación actual: todo lo conocido hasta la última venta.
    hoy = lineas["fecha"].max().normalize() + pd.Timedelta(days=1)
    x_hoy = variables(lineas, clientes, hoy, sucursales)
    p_hoy = probabilidad(modelo, x_hoy)
    kmeans = modelo.named_steps["union"].transformer_list[1][1]
    segmento = pd.Series(kmeans.predict(x_hoy.to_numpy(np.float32)), index=x_hoy.index)
    referencia = x_tr[y_tr == 0].median()

    perfiles = x_hoy.groupby(segmento).mean()
    general = x_hoy.mean()
    campanas = {int(s): campana(perfiles.loc[s], general) for s in perfiles.index}
    nombres = clientes.set_index("cliente_id")["nombre"]
    riesgo = pd.DataFrame({"cliente_id": x_hoy.index, "nombre": nombres.reindex(x_hoy.index).values,
                           "probabilidad": p_hoy.round(4), "segmento": segmento.values,
                           "recencia_dias": x_hoy["recencia_dias"].round().values})
    riesgo = riesgo[riesgo["probabilidad"] >= umbral].sort_values("probabilidad", ascending=False)
    riesgo["campana"] = riesgo["segmento"].map(campanas)

    ejemplo = {}
    if len(riesgo):
        # El caso más informativo: el cliente en riesgo que compró más recientemente.
        cid = int(riesgo.sort_values("recencia_dias").iloc[0]["cliente_id"])
        ejemplo = {"cliente_id": cid, "razones": explicar(modelo, x_hoy.loc[cid], referencia)}

    salida = Path(cfg.directorio_salida)
    salida.mkdir(parents=True, exist_ok=True)
    exportar_onnx(modelo, x_tr.shape[1], salida / "modelo_abandono.onnx")
    ficha = {
        "version_formato": 1,
        "archivo_modelo": "modelo_abandono.onnx",
        "entrada": "variables",
        "clasificador": elegido,
        "umbral": umbral,
        "horizonte_dias": h,
        "fecha_corte": corte_prueba.date().isoformat(),
        "cortes_entrenamiento": [c.date().isoformat() for c in cortes],
        "k_segmentos": k,
        "variables": list(x_tr.columns),
        "referencia": {c: float(v) for c, v in referencia.items()},
        "metricas": comparacion[elegido],
        "linea_base": {**base, "regla": f"recencia > {cfg.dias_linea_base} dias"},
        "comparacion": comparacion,
        "importancia": {c: round(float(v), 4) for c, v in importancia.items()},
        "margen_por_cliente_q": round(margen, 2),
        "parametros": asdict(cfg),
    }
    (salida / "metrics.json").write_text(json.dumps(ficha, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
    return {"ficha": ficha, "validacion": validacion, "tabla_umbral": tablas[elegido],
            "importancia": importancia, "riesgo": riesgo, "perfiles": perfiles,
            "campanas": campanas, "ejemplo": ejemplo, "modelo": modelo, "x_prueba": x_te}


def main() -> None:
    url = os.environ.get("DB_URL")
    if not url:
        raise SystemExit("Falta la variable de entorno DB_URL")
    r = ejecutar(cargar_datos(url), Config.desde_entorno())
    f = r["ficha"]
    filas = {"linea_base": f["linea_base"], **f["comparacion"]}
    print(pd.DataFrame(filas).T.drop(columns=["matriz_confusion", "regla"], errors="ignore"))
    print(f"Elegido: {f['clasificador']}  umbral: {f['umbral']}  "
          f"matriz: {f['metricas']['matriz_confusion']}")
    print(r["tabla_umbral"].to_string(index=False))
    print(r["importancia"].head(8).round(4).to_string())
    print(r["riesgo"].head(15).to_string(index=False))
    print("Clientes en riesgo:", len(r["riesgo"]), "| ejemplo:", r["ejemplo"])


if __name__ == "__main__":
    main()
