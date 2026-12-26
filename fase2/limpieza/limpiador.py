from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# =============================================================================
# Utilidades de normalización reutilizables
# =============================================================================

_SUFIJOS_LAB = re.compile(
    r"\b(s\.?\s*a\.?(\s+de\s+c\.?\s*v\.?)?|inc\.?|ltda\.?|corp\.?|s\.?\s*r\.?\s*l\.?)\b",
    flags=re.IGNORECASE,
)


def normalizar_booleano(valor: Any) -> bool | None:
    if pd.isna(valor):
        return None
    if isinstance(valor, (bool, np.bool_)):
        return bool(valor)
    s = str(valor).strip().lower()
    if s in {"1", "true", "t", "si", "sí", "s", "yes", "y"}:
        return True
    if s in {"0", "false", "f", "no", "n"}:
        return False
    return None


def normalizar_genero(valor: Any) -> str | None:
    if pd.isna(valor):
        return None
    s = str(valor).strip().lower()
    if s in {"m", "masculino", "hombre", "male"}:
        return "M"
    if s in {"f", "femenino", "mujer", "female"}:
        return "F"
    return None


def normalizar_nombre_laboratorio(valor: Any) -> str | None:
    if pd.isna(valor):
        return None
    texto = str(valor).strip()
    texto = _SUFIJOS_LAB.sub("", texto)
    texto = re.sub(r"[.,]+$", "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    if not texto:
        return None
    # Preserva nombres compuestos limpios con capitalización consistente
    palabras_menores = {"de", "del", "la", "las", "los", "y"}
    partes = texto.split(" ")
    resultado = [
        p.lower() if (i > 0 and p.lower() in palabras_menores) else p.capitalize()
        for i, p in enumerate(partes)
    ]
    return " ".join(resultado)


def parsear_fecha_nacimiento(
    valor: Any,
    anio_min: int = 1910,
    anio_max: int | None = None,
) -> tuple[pd.Timestamp, bool, bool]:
    """
    Parsea fechas de nacimiento en formatos YYYY-MM-DD, DD/MM/YYYY y DD-MM-YY.
    Retorna: (timestamp_o_NaT, formato_corregido, fecha_imposible).
    """
    if anio_max is None:
        anio_max = datetime.now().year
    if pd.isna(valor):
        return pd.NaT, False, False

    s = str(valor).strip()
    if not s:
        return pd.NaT, False, False

    # Formato estándar ISO YYYY-MM-DD
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        dt = pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
        if pd.isna(dt) or dt.year < anio_min or dt.year > anio_max:
            return pd.NaT, False, True
        return dt, False, False

    # Formato DD/MM/YYYY
    if re.match(r"^\d{2}/\d{2}/\d{4}$", s):
        dt = pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")
        if pd.isna(dt) or dt.year < anio_min or dt.year > anio_max:
            return pd.NaT, True, True
        return dt, True, False

    # Formato DD-MM-YY (ajusta siglos: si queda en el futuro, resta 100 años)
    if re.match(r"^\d{2}-\d{2}-\d{2}$", s):
        dt = pd.to_datetime(s, format="%d-%m-%y", errors="coerce")
        if pd.isna(dt):
            return pd.NaT, True, True
        if dt.year > anio_max:
            dt = dt.replace(year=dt.year - 100)
        if dt.year < anio_min or dt.year > anio_max:
            return pd.NaT, True, True
        return dt, True, False

    # Fallback genérico
    dt = pd.to_datetime(s, errors="coerce", dayfirst=True)
    if pd.isna(dt) or dt.year < anio_min or dt.year > anio_max:
        return pd.NaT, True, True
    return dt, True, False


def parsear_fecha_hora(
    valor: Any,
    anio_min: int = 2000,
    anio_max: int | None = None,
) -> tuple[pd.Timestamp, bool, bool]:
    """
    Unifica timestamps en formatos YYYY-MM-DD HH:MM:SS, ISO con T, y DD/MM/YYYY HH:MM.
    Retorna: (timestamp_o_NaT, formato_corregido, fecha_imposible).
    """
    if anio_max is None:
        anio_max = datetime.now().year + 1
    if pd.isna(valor):
        return pd.NaT, False, False

    s = str(valor).strip()
    if not s:
        return pd.NaT, False, False

    formatos = [
        ("%Y-%m-%d %H:%M:%S", False),
        ("%Y-%m-%dT%H:%M:%S", True),
        ("%d/%m/%Y %H:%M", True),
        ("%d/%m/%Y %H:%M:%S", True),
        ("%Y-%m-%d", True),
    ]
    for fmt, corregido in formatos:
        try:
            dt = pd.to_datetime(s, format=fmt)
            if dt.year < anio_min or dt.year > anio_max:
                return pd.NaT, corregido, True
            return dt, corregido, False
        except ValueError:
            continue

    dt = pd.to_datetime(s, errors="coerce", dayfirst=True)
    if pd.isna(dt) or dt.year < anio_min or dt.year > anio_max:
        return pd.NaT, True, True
    return dt, True, False


# =============================================================================
# Funciones de limpieza por tabla
# =============================================================================


def limpiar_sucursal(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    antes = _resumen_tabla(df)
    limpio = df.copy()

    dup_exactos = int(limpio.duplicated().sum())
    limpio = limpio.drop_duplicates().copy()

    limpio["sucursal_id"] = pd.to_numeric(
        limpio["sucursal_id"], errors="coerce"
    ).astype("Int64")
    limpio["nombre"] = limpio["nombre"].astype(str).str.strip()
    limpio["region"] = limpio["region"].astype(str).str.strip()
    limpio["fecha_apertura"] = pd.to_datetime(limpio["fecha_apertura"], errors="coerce")
    limpio["estado"] = limpio["estado"].astype(str).str.strip().str.lower()

    limpio = limpio.dropna(subset=["sucursal_id"]).drop_duplicates(
        subset=["sucursal_id"]
    )
    limpio["sucursal_id"] = limpio["sucursal_id"].astype(int)

    return limpio.reset_index(drop=True), {
        "antes": antes,
        "despues": _resumen_tabla(limpio),
        "duplicados_exactos_eliminados": dup_exactos,
        "duplicados_logicos_eliminados": 0,
        "fechas_corregidas": 0,
        "fechas_imposibles": 0,
        "atipicos_tratados": 0,
        "nombres_normalizados": 0,
    }


def limpiar_producto(
    df: pd.DataFrame,
    df_detalle_raw: pd.DataFrame | None = None,
    ratio_max_precio_costo: float = 20.0,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    antes = _resumen_tabla(df)
    limpio = df.copy()

    dup_exactos = int(limpio.duplicated().sum())
    limpio = limpio.drop_duplicates().copy()

    limpio["producto_id"] = pd.to_numeric(limpio["producto_id"], errors="coerce")
    limpio = limpio.dropna(subset=["producto_id"]).copy()
    limpio["producto_id"] = limpio["producto_id"].astype(int)

    dup_logicos = int(limpio.duplicated(subset=["producto_id"]).sum())
    limpio = limpio.drop_duplicates(subset=["producto_id"], keep="first").copy()

    # Normalización de texto y laboratorios
    labs_orig = limpio["laboratorio"].astype(str).str.strip()
    limpio["laboratorio"] = limpio["laboratorio"].apply(normalizar_nombre_laboratorio)
    labs_norm = int((labs_orig != limpio["laboratorio"].astype(str)).sum())

    limpio["nombre"] = limpio["nombre"].astype(str).str.strip()
    limpio["principio_activo"] = (
        limpio["principio_activo"].astype(str).str.strip().str.lower()
    )
    limpio["presentacion"] = limpio["presentacion"].astype(str).str.strip()
    limpio["categoria"] = limpio["categoria"].astype(str).str.strip().str.lower()
    limpio["requiere_receta"] = limpio["requiere_receta"].apply(normalizar_booleano)

    # Precios y costos numéricos
    limpio["precio_venta"] = pd.to_numeric(limpio["precio_venta"], errors="coerce")
    limpio["costo"] = pd.to_numeric(limpio["costo"], errors="coerce")

    # Calcular mediana válida de precio_unitario por producto en detalle_venta (si existe)
    medianas_precio: dict[int, float] = {}
    if df_detalle_raw is not None and not df_detalle_raw.empty:
        det_tmp = df_detalle_raw[["producto_id", "precio_unitario"]].copy()
        det_tmp["producto_id"] = pd.to_numeric(det_tmp["producto_id"], errors="coerce")
        det_tmp["precio_unitario"] = pd.to_numeric(
            det_tmp["precio_unitario"], errors="coerce"
        )
        det_tmp = det_tmp[
            (det_tmp["producto_id"].notna()) & (det_tmp["precio_unitario"] > 0)
        ]
        medianas_precio = (
            det_tmp.groupby(det_tmp["producto_id"].astype(int))["precio_unitario"]
            .median()
            .to_dict()
        )

    # Detectar y corregir atípicos en precio_venta (<= 0 o > ratio_max * costo)
    es_atipico = (
        limpio["precio_venta"].isna()
        | (limpio["precio_venta"] <= 0)
        | (
            limpio["costo"].notna()
            & (limpio["costo"] > 0)
            & (limpio["precio_venta"] > limpio["costo"] * ratio_max_precio_costo)
        )
    )
    atipicos_tratados = int(es_atipico.sum())
    for idx in limpio[es_atipico].index:
        pid = int(limpio.at[idx, "producto_id"])
        if pid in medianas_precio:
            limpio.at[idx, "precio_venta"] = round(float(medianas_precio[pid]), 2)
        elif pd.notna(limpio.at[idx, "costo"]) and limpio.at[idx, "costo"] > 0:
            # Fallback conservador si no hay referencia en detalle_venta
            limpio.at[idx, "precio_venta"] = round(
                float(limpio.at[idx, "costo"] * 2.0), 2
            )

    return limpio.reset_index(drop=True), {
        "antes": antes,
        "despues": _resumen_tabla(limpio),
        "duplicados_exactos_eliminados": dup_exactos,
        "duplicados_logicos_eliminados": dup_logicos,
        "fechas_corregidas": 0,
        "fechas_imposibles": 0,
        "atipicos_tratados": atipicos_tratados,
        "nombres_normalizados": labs_norm,
    }


def limpiar_cliente(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    antes = _resumen_tabla(df)
    limpio = df.copy()

    dup_exactos = int(limpio.duplicated().sum())
    limpio = limpio.drop_duplicates().copy()

    limpio["cliente_id"] = pd.to_numeric(limpio["cliente_id"], errors="coerce")
    limpio = limpio.dropna(subset=["cliente_id"]).copy()
    limpio["cliente_id"] = limpio["cliente_id"].astype(int)

    # Duplicados lógicos: mismo cliente_id con diferencias de capitalización en nombre
    dup_logicos = int(limpio.duplicated(subset=["cliente_id"]).sum())
    limpio = limpio.drop_duplicates(subset=["cliente_id"], keep="first").copy()

    # Normalizar textos, género y booleano
    limpio["nombre"] = limpio["nombre"].astype(str).str.strip()
    limpio["genero"] = limpio["genero"].apply(normalizar_genero)
    limpio["afiliado_lealtad"] = limpio["afiliado_lealtad"].apply(normalizar_booleano)

    # Nulos: conservar correo como NaN (no inventar correos), imputar municipio como 'Desconocido'
    limpio["correo"] = limpio["correo"].replace(r"^\s*$", np.nan, regex=True)
    limpio["municipio"] = (
        limpio["municipio"]
        .replace(r"^\s*$", np.nan, regex=True)
        .fillna("Desconocido")
        .astype(str)
        .str.strip()
    )

    # Fechas de nacimiento y registro
    parsed_nac = limpio["fecha_nacimiento"].apply(parsear_fecha_nacimiento)
    limpio["fecha_nacimiento"] = [p[0] for p in parsed_nac]
    fechas_corregidas = sum(1 for p in parsed_nac if p[1])
    fechas_imposibles = sum(1 for p in parsed_nac if p[2])

    limpio["fecha_registro"] = pd.to_datetime(limpio["fecha_registro"], errors="coerce")

    return limpio.reset_index(drop=True), {
        "antes": antes,
        "despues": _resumen_tabla(limpio),
        "duplicados_exactos_eliminados": dup_exactos,
        "duplicados_logicos_eliminados": dup_logicos,
        "fechas_corregidas": fechas_corregidas,
        "fechas_imposibles": fechas_imposibles,
        "atipicos_tratados": fechas_imposibles,
        "nombres_normalizados": 0,
    }


def limpiar_detalle_venta(
    df: pd.DataFrame,
    df_producto_limpio: pd.DataFrame,
    cantidad_max_valida: int = 100,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    antes = _resumen_tabla(df)
    limpio = df.copy()

    dup_exactos = int(limpio.duplicated().sum())
    limpio = limpio.drop_duplicates().copy()

    for col in ["detalle_id", "venta_id", "producto_id"]:
        limpio[col] = pd.to_numeric(limpio[col], errors="coerce")
    limpio = limpio.dropna(subset=["detalle_id", "venta_id", "producto_id"]).copy()
    for col in ["detalle_id", "venta_id", "producto_id"]:
        limpio[col] = limpio[col].astype(int)

    dup_logicos = int(limpio.duplicated(subset=["detalle_id"]).sum())
    limpio = limpio.drop_duplicates(subset=["detalle_id"], keep="first").copy()

    for col in ["cantidad", "precio_unitario", "descuento"]:
        limpio[col] = pd.to_numeric(limpio[col], errors="coerce")

    # 1. Excluir cantidades imposibles (<= 0 o > cantidad_max_valida)
    mask_cant_invalida = (
        limpio["cantidad"].isna()
        | (limpio["cantidad"] <= 0)
        | (limpio["cantidad"] > cantidad_max_valida)
    )
    atipicos_cantidad = int(mask_cant_invalida.sum())
    limpio = limpio[~mask_cant_invalida].copy()
    limpio["cantidad"] = limpio["cantidad"].astype(int)

    # 2. Corregir precio_unitario <= 0 usando el catálogo limpio
    precios_catalogo = df_producto_limpio.set_index("producto_id")[
        "precio_venta"
    ].to_dict()
    mask_precio_invalido = limpio["precio_unitario"].isna() | (
        limpio["precio_unitario"] <= 0
    )
    atipicos_precio = int(mask_precio_invalido.sum())
    for idx in limpio[mask_precio_invalido].index:
        pid = int(limpio.at[idx, "producto_id"])
        if pid in precios_catalogo and pd.notna(precios_catalogo[pid]):
            limpio.at[idx, "precio_unitario"] = float(precios_catalogo[pid])

    # 3. Validar descuento en [0, 100]
    limpio["descuento"] = limpio["descuento"].fillna(0.0)
    mask_desc_invalido = (limpio["descuento"] < 0) | (limpio["descuento"] > 100)
    atipicos_desc = int(mask_desc_invalido.sum())
    limpio.loc[mask_desc_invalido, "descuento"] = 0.0

    return limpio.reset_index(drop=True), {
        "antes": antes,
        "despues": _resumen_tabla(limpio),
        "duplicados_exactos_eliminados": dup_exactos,
        "duplicados_logicos_eliminados": dup_logicos,
        "fechas_corregidas": 0,
        "fechas_imposibles": 0,
        "atipicos_tratados": atipicos_cantidad + atipicos_precio + atipicos_desc,
        "nombres_normalizados": 0,
    }


def limpiar_venta(
    df: pd.DataFrame,
    df_detalle_limpio: pd.DataFrame,
    ventana_duplicado_seg: int = 60,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    antes = _resumen_tabla(df)
    limpio = df.copy()

    dup_exactos = int(limpio.duplicated().sum())
    limpio = limpio.drop_duplicates().copy()

    limpio["venta_id"] = pd.to_numeric(limpio["venta_id"], errors="coerce")
    limpio = limpio.dropna(subset=["venta_id"]).copy()
    limpio["venta_id"] = limpio["venta_id"].astype(int)

    # Duplicado lógico 1: mismo venta_id repetido con diferencias menores
    dup_id = int(limpio.duplicated(subset=["venta_id"]).sum())
    limpio = limpio.drop_duplicates(subset=["venta_id"], keep="first").copy()

    # Fechas en múltiples formatos
    parsed_dt = limpio["fecha"].apply(parsear_fecha_hora)
    limpio["fecha"] = [p[0] for p in parsed_dt]
    fechas_corregidas = sum(1 for p in parsed_dt if p[1])
    fechas_imposibles = sum(1 for p in parsed_dt if p[2])
    limpio = limpio.dropna(subset=["fecha"]).copy()

    # Tipos numéricos (cliente_id puede ser nulo: venta anónima válida)
    limpio["sucursal_id"] = pd.to_numeric(limpio["sucursal_id"], errors="coerce")
    limpio["cliente_id"] = pd.to_numeric(limpio["cliente_id"], errors="coerce").astype(
        "Int64"
    )
    limpio["total"] = pd.to_numeric(limpio["total"], errors="coerce")

    # Eliminar ventas sin sucursal_id (requerida para análisis por sucursal/región)
    limpio = limpio.dropna(subset=["sucursal_id"]).copy()
    limpio["sucursal_id"] = limpio["sucursal_id"].astype(int)

    # Imputar total nulo recalculando desde detalle_venta limpio
    if not df_detalle_limpio.empty:
        subtotales = (
            df_detalle_limpio.assign(
                subtotal=df_detalle_limpio["cantidad"]
                * df_detalle_limpio["precio_unitario"]
                * (1.0 - df_detalle_limpio["descuento"] / 100.0)
            )
            .groupby("venta_id")["subtotal"]
            .sum()
            .round(2)
            .to_dict()
        )
        mask_total_nulo = limpio["total"].isna() | (limpio["total"] <= 0)
        for idx in limpio[mask_total_nulo].index:
            vid = int(limpio.at[idx, "venta_id"])
            if vid in subtotales:
                limpio.at[idx, "total"] = subtotales[vid]

    limpio = limpio.dropna(subset=["total"]).copy()
    limpio = limpio[limpio["total"] > 0].copy()

    # Duplicado lógico 2: misma sucursal, cliente identificado y total dentro de 60 segundos
    dup_cercanos = 0
    con_cliente = limpio[limpio["cliente_id"].notna()].sort_values(
        ["sucursal_id", "cliente_id", "total", "fecha"]
    )
    if not con_cliente.empty:
        diffs = (
            con_cliente.groupby(["sucursal_id", "cliente_id", "total"])["fecha"]
            .diff()
            .dt.total_seconds()
        )
        ids_dup = con_cliente.loc[diffs <= ventana_duplicado_seg, "venta_id"].tolist()
        dup_cercanos = len(ids_dup)
        if ids_dup:
            limpio = limpio[~limpio["venta_id"].isin(ids_dup)].copy()

    return limpio.reset_index(drop=True), {
        "antes": antes,
        "despues": _resumen_tabla(limpio),
        "duplicados_exactos_eliminados": dup_exactos,
        "duplicados_logicos_eliminados": dup_id + dup_cercanos,
        "fechas_corregidas": fechas_corregidas,
        "fechas_imposibles": fechas_imposibles,
        "atipicos_tratados": fechas_imposibles,
        "nombres_normalizados": 0,
    }


# =============================================================================
# Orquestador y reporte antes/después
# =============================================================================


def _resumen_tabla(df: pd.DataFrame) -> dict[str, Any]:
    return {
        "filas": int(len(df)),
        "nulos_totales": int(df.isna().sum().sum()),
        "nulos_por_columna": {k: int(v) for k, v in df.isna().sum().items() if v > 0},
    }


def limpiar_dataset(
    tablas: dict[str, pd.DataFrame],
) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """
    Ejecuta la limpieza completa en el orden de dependencias correcto.
    Acepta un diccionario con claves: sucursal, producto, cliente, detalle_venta, venta.
    """
    limpias: dict[str, pd.DataFrame] = {}
    reporte: dict[str, Any] = {}

    if "sucursal" in tablas:
        limpias["sucursal"], reporte["sucursal"] = limpiar_sucursal(tablas["sucursal"])

    if "producto" in tablas:
        limpias["producto"], reporte["producto"] = limpiar_producto(
            tablas["producto"], df_detalle_raw=tablas.get("detalle_venta")
        )

    if "cliente" in tablas:
        limpias["cliente"], reporte["cliente"] = limpiar_cliente(tablas["cliente"])

    if "detalle_venta" in tablas:
        limpias["detalle_venta"], reporte["detalle_venta"] = limpiar_detalle_venta(
            tablas["detalle_venta"],
            df_producto_limpio=limpias.get("producto", pd.DataFrame()),
        )

    if "venta" in tablas:
        limpias["venta"], reporte["venta"] = limpiar_venta(
            tablas["venta"],
            df_detalle_limpio=limpias.get("detalle_venta", pd.DataFrame()),
        )

    return limpias, reporte


def generar_reporte_markdown(reporte: dict[str, Any]) -> str:
    lineas = [
        "# Reporte de Calidad y Limpieza de Datos (Antes vs. Después)\n",
        "| Tabla | Filas antes | Filas después | Nulos antes | Nulos después | Dup. exactos | Dup. lógicos | Fechas corregidas | Atípicos tratados | Nombres normalizados |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for nombre, r in reporte.items():
        lineas.append(
            f"| `{nombre}` | {r['antes']['filas']} | {r['despues']['filas']} | "
            f"{r['antes']['nulos_totales']} | {r['despues']['nulos_totales']} | "
            f"{r['duplicados_exactos_eliminados']} | {r['duplicados_logicos_eliminados']} | "
            f"{r['fechas_corregidas']} | {r['atipicos_tratados']} | {r['nombres_normalizados']} |"
        )
    return "\n".join(lineas) + "\n"


def limpiar_directorio_csv(
    input_dir: str | Path, output_dir: str | Path
) -> dict[str, Any]:
    in_path = Path(input_dir)
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    nombres = ["sucursal", "producto", "cliente", "detalle_venta", "venta"]
    tablas = {
        n: pd.read_csv(in_path / f"{n}.csv", dtype=str)
        for n in nombres
        if (in_path / f"{n}.csv").exists()
    }

    limpias, reporte = limpiar_dataset(tablas)

    for nombre, df in limpias.items():
        df.to_csv(out_path / f"{nombre}.csv", index=False)

    (out_path / "reporte_limpieza.json").write_text(
        json.dumps(reporte, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_path / "reporte_limpieza.md").write_text(
        generar_reporte_markdown(reporte), encoding="utf-8"
    )
    return reporte


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Limpieza reutilizable de datos de farmacia."
    )
    parser.add_argument("--input", required=True, help="Carpeta con los CSV crudos")
    parser.add_argument(
        "--output", required=True, help="Carpeta de salida para CSV limpios y reporte"
    )
    args = parser.parse_args()

    rep = limpiar_directorio_csv(args.input, args.output)
    print(generar_reporte_markdown(rep))
