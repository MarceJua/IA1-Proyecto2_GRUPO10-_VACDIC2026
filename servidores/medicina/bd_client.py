"""Cliente MCP (Streamable HTTP) hacia el Servidor 4 · Base de Datos (:8004/mcp).

Según PR2.pdf:
- Medicina no tiene base de datos propia.
- Las existencias se consultan por MCP al servidor de Base de Datos (tool `consultar`
  sobre la vista de inventario) usando un token JWT de servicio con rol `farmaceutico`.
- El nombre de la vista de inventario se puede configurar por variable de entorno
  (BD_INVENTARIO_VISTA) o descubrir automáticamente con `listar_vistas` y `describir_vista`
  para adaptarse al esquema definitivo de roles.sql sin hardcoding.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from auth import crear_token_servicio

_TEXTO_SEGURO_RE = re.compile(r"^[a-zA-Z0-9áéíóúÁÉÍÓÚñÑüÜ\s\-\.\+/%]+$")
_IDENTIFICADOR_SQL_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_\.]*$")


def _validar_valor_busqueda(valor: str, campo: str) -> str:
    limpio = valor.strip()
    if not limpio or len(limpio) > 100 or not _TEXTO_SEGURO_RE.match(limpio):
        raise ValueError(f"Valor inválido para '{campo}': solo se permiten caracteres alfanuméricos y espacios.")
    return limpio.replace("'", "''")


def _extraer_texto_tool(result: Any) -> str:
    partes: list[str] = []
    for item in getattr(result, "content", []) or []:
        texto = getattr(item, "text", None)
        if texto:
            partes.append(texto)
    return "\n".join(partes).strip()


def _parsear_json_o_tabla(texto: str) -> Any:
    if not texto:
        return []
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        pass
    # Respaldo si el servidor devuelve tabla Markdown (| col1 | col2 |)
    lineas = [l.strip() for l in texto.splitlines() if l.strip().startswith("|")]
    if len(lineas) >= 3:
        encabezados = [c.strip() for c in lineas[0].strip("|").split("|")]
        filas: list[dict[str, Any]] = []
        for linea in lineas[2:]:
            valores = [c.strip() for c in linea.strip("|").split("|")]
            if len(valores) == len(encabezados):
                filas.append(dict(zip(encabezados, valores)))
        return filas
    return texto


def _extraer_filas(datos: Any) -> list[dict[str, Any]]:
    if isinstance(datos, list):
        return [f for f in datos if isinstance(f, dict)]
    if isinstance(datos, dict):
        for clave in ("filas", "rows", "resultados", "data", "items"):
            val = datos.get(clave)
            if isinstance(val, list):
                if val and isinstance(val[0], dict):
                    return val
                cols = datos.get("columnas") or datos.get("columns")
                if cols and isinstance(cols, list) and val and isinstance(val[0], list):
                    return [dict(zip(cols, fila)) for fila in val]
    return []


def _descubrir_nombre_vista(datos_vistas: Any) -> str:
    """Encuentra el nombre de la vista de inventario devuelta por listar_vistas."""
    candidatas: list[str] = []
    if isinstance(datos_vistas, list):
        for item in datos_vistas:
            if isinstance(item, str):
                candidatas.append(item)
            elif isinstance(item, dict):
                for k in ("nombre", "vista", "table_name", "name"):
                    if k in item and isinstance(item[k], str):
                        candidatas.append(item[k])
    elif isinstance(datos_vistas, dict):
        for clave in ("vistas", "views", "filas", "rows", "tablas"):
            val = datos_vistas.get(clave)
            if isinstance(val, list):
                return _descubrir_nombre_vista(val)
    elif isinstance(datos_vistas, str):
        for token in re.findall(r"[a-zA-Z_][a-zA-Z0-9_\.]*", datos_vistas):
            if "inventario" in token.lower() or "existencia" in token.lower():
                candidatas.append(token)

    for c in candidatas:
        if "inventario" in c.lower() or "existencia" in c.lower():
            if _IDENTIFICADOR_SQL_RE.match(c):
                return c

    return os.environ.get("BD_INVENTARIO_VISTA", "v_inventario_actual")


def _detectar_columnas(datos_desc: Any) -> tuple[str, str, str, str | None]:
    """Detecta nombres de columnas de producto, sucursal, existencias y fecha."""
    col_names: list[str] = []
    if isinstance(datos_desc, list):
        for item in datos_desc:
            if isinstance(item, str):
                col_names.append(item)
            elif isinstance(item, dict):
                for k in ("columna", "column_name", "nombre", "name"):
                    if k in item and isinstance(item[k], str):
                        col_names.append(item[k])
    elif isinstance(datos_desc, dict):
        for k in ("columnas", "columns", "filas", "rows"):
            if isinstance(datos_desc.get(k), list):
                return _detectar_columnas(datos_desc[k])

    def elegir(preferencias: list[str], defecto: str) -> str:
        lower_map = {c.lower(): c for c in col_names if _IDENTIFICADOR_SQL_RE.match(c)}
        for pref in preferencias:
            if pref in lower_map:
                return lower_map[pref]
        for lc, orig in lower_map.items():
            for pref in preferencias:
                if pref in lc:
                    return orig
        return defecto

    col_prod = elegir(["producto", "nombre_producto", "medicamento", "nombre"], "producto")
    col_suc = elegir(["sucursal", "nombre_sucursal"], "sucursal")
    col_exist = elegir(["existencias", "stock", "cantidad", "unidades"], "existencias")
    col_fecha = None
    lower_set = {c.lower(): c for c in col_names if _IDENTIFICADOR_SQL_RE.match(c)}
    for cand in ("fecha", "fecha_actualizacion", "ultima_fecha"):
        if cand in lower_set:
            col_fecha = lower_set[cand]
            break

    return col_prod, col_suc, col_exist, col_fecha


def _normalizar_fila_existencia(fila: dict[str, Any]) -> dict[str, Any]:
    lower = {k.lower(): v for k, v in fila.items()}
    producto = (
        lower.get("producto")
        or lower.get("nombre_producto")
        or lower.get("medicamento")
        or lower.get("nombre")
        or ""
    )
    principio = lower.get("principio_activo") or ""
    presentacion = lower.get("presentacion") or ""
    sucursal = lower.get("sucursal") or lower.get("nombre_sucursal") or ""
    existencias_raw = (
        lower.get("existencias")
        if "existencias" in lower
        else lower.get("stock", lower.get("unidades", 0))
    )
    try:
        existencias = int(float(existencias_raw))
    except (TypeError, ValueError):
        existencias = 0

    salida: dict[str, Any] = {
        "producto": str(producto),
        "sucursal": str(sucursal),
        "existencias": existencias,
        "disponible": existencias > 0,
    }
    if principio:
        salida["principio_activo"] = str(principio)
    if presentacion:
        salida["presentacion"] = str(presentacion)
    if "fecha" in lower and lower["fecha"] is not None:
        salida["fecha"] = str(lower["fecha"])
    return salida


def get_bd_mcp_url() -> str:
    url = os.environ.get("BD_MCP_URL", "").strip()
    if url:
        return url
    host = os.environ.get("TAILSCALE_INT2_IP", "localhost").strip() or "localhost"
    return f"http://{host}:8004/mcp"


async def consultar_existencias_mcp(
    medicamento: str,
    sucursal: str | None = None,
    timeout_segundos: float = 10.0,
) -> dict[str, Any]:
    """Consulta existencias en el Servidor 4 (Base de Datos) vía MCP Streamable HTTP."""
    med_sql = _validar_valor_busqueda(medicamento, "medicamento")
    suc_sql = _validar_valor_busqueda(sucursal, "sucursal") if sucursal and sucursal.strip() else None

    bd_url = get_bd_mcp_url()
    token = crear_token_servicio(rol="farmaceutico", sub="servicio-medicina")
    headers = {
        "Authorization": f"Bearer {token}",
    }
    origin_cfg = os.environ.get("MCP_CLIENT_ORIGIN", "").strip()
    if origin_cfg:
        headers["Origin"] = origin_cfg

    try:
        async with streamablehttp_client(
            bd_url,
            headers=headers,
            timeout=timeout_segundos,
        ) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                # 1. Determinar la vista de inventario permitida para rol farmaceutico
                vista = os.environ.get("BD_INVENTARIO_VISTA", "").strip()
                if not vista or not _IDENTIFICADOR_SQL_RE.match(vista):
                    res_vistas = await session.call_tool("listar_vistas", {})
                    datos_vistas = _parsear_json_o_tabla(_extraer_texto_tool(res_vistas))
                    vista = _descubrir_nombre_vista(datos_vistas)

                # 2. Inspeccionar columnas disponibles para construir SELECT exacto
                col_prod, col_suc, col_exist, col_fecha = "producto", "sucursal", "existencias", None
                try:
                    res_desc = await session.call_tool("describir_vista", {"nombre": vista})
                    datos_desc = _parsear_json_o_tabla(_extraer_texto_tool(res_desc))
                    col_prod, col_suc, col_exist, col_fecha = _detectar_columnas(datos_desc)
                except Exception:
                    pass

                # 3. Construir SELECT de solo lectura (sin parámetros dinámicos peligrosos)
                condiciones = [f"LOWER({col_prod}) LIKE LOWER('%{med_sql}%')"]
                if suc_sql:
                    if suc_sql.isdigit():
                        condiciones.append(f"sucursal_id = {int(suc_sql)}")
                    else:
                        condiciones.append(f"LOWER({col_suc}) LIKE LOWER('%{suc_sql}%')")
                else:
                    condiciones.append(f"{col_exist} > 0")

                where_clause = " AND ".join(condiciones)
                if col_fecha:
                    sql = (
                        f"SELECT DISTINCT ON ({col_prod}, {col_suc}) * "
                        f"FROM {vista} "
                        f"WHERE {where_clause} "
                        f"ORDER BY {col_prod}, {col_suc}, {col_fecha} DESC"
                    )
                else:
                    sql = (
                        f"SELECT * FROM {vista} "
                        f"WHERE {where_clause} "
                        f"ORDER BY {col_suc}, {col_prod}"
                    )

                res_consulta = await session.call_tool("consultar", {"sql": sql, "limite": 100})
                if getattr(res_consulta, "isError", False):
                    return {
                        "ok": False,
                        "error": f"El servidor de Base de Datos devolvió un error: {_extraer_texto_tool(res_consulta)}",
                        "existencias": [],
                        "fuente_mcp": bd_url,
                    }

                datos_filas = _parsear_json_o_tabla(_extraer_texto_tool(res_consulta))
                filas_raw = _extraer_filas(datos_filas)
                filas_norm = [_normalizar_fila_existencia(f) for f in filas_raw]
                if sucursal and sucursal.strip():
                    suc_objetivo = sucursal.strip().lower()
                    exactas = [f for f in filas_norm if f["sucursal"].strip().lower() == suc_objetivo]
                    if exactas:
                        filas_norm = exactas

                return {
                    "ok": True,
                    "medicamento_consultado": medicamento,
                    "sucursal_consultada": sucursal or "todas",
                    "vista_consultada": vista,
                    "total_unidades": sum(f["existencias"] for f in filas_norm),
                    "hay_existencias": any(f["existencias"] > 0 for f in filas_norm),
                    "existencias": filas_norm,
                    "fuente_mcp": bd_url,
                }

    except (httpx.ConnectError, httpx.TimeoutException, OSError) as exc:
        return {
            "ok": False,
            "error": (
                f"No fue posible conectar con el servidor de Base de Datos en {bd_url} ({type(exc).__name__}). "
                "Verifique que el Servidor 4 (:8004/mcp) esté encendido y accesible en Tailscale."
            ),
            "medicamento_consultado": medicamento,
            "sucursal_consultada": sucursal or "todas",
            "hay_existencias": False,
            "existencias": [],
            "fuente_mcp": bd_url,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"Error al consultar existencias por MCP: {exc}",
            "medicamento_consultado": medicamento,
            "sucursal_consultada": sucursal or "todas",
            "hay_existencias": False,
            "existencias": [],
            "fuente_mcp": bd_url,
        }
