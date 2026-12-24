"""Pruebas automatizadas del Servidor 1 MCP · Medicina (Python + SWI-Prolog janus).

Usa un cliente MCP real (streamablehttp_client + ClientSession) contra:
1. El servidor MCP real de Medicina levantado en un puerto efímero.
2. Un servidor MCP simulado de Base de Datos que valida el JWT de servicio
   con rol `farmaceutico` y responde a `listar_vistas`, `describir_vista` y `consultar`.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import pytest_asyncio
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.server.fastmcp import FastMCP

# Asegurar importación directa de los módulos de servidores/medicina/
MEDICINA_DIR = Path(__file__).resolve().parents[1]
if str(MEDICINA_DIR) not in sys.path:
    sys.path.insert(0, str(MEDICINA_DIR))

TEST_JWT_SECRET = "clave-super-secreta-pruebas-medicina-2026"
os.environ["JWT_SECRET"] = TEST_JWT_SECRET

from auth import SecurityMiddleware  # noqa: E402
from server import crear_app_asgi  # noqa: E402


def _puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _firmar_jwt(
    rol: str = "farmaceutico",
    sub: str = "farm.zona10",
    sucursal_id: int = 2,
    exp_delta: int = 600,
    secret: str = TEST_JWT_SECRET,
) -> str:
    payload = {
        "sub": sub,
        "rol": rol,
        "cliente_id": 15 if rol == "cliente" else None,
        "sucursal_id": sucursal_id,
        "exp": int(time.time()) + exp_delta,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def _crear_mock_bd_app() -> SecurityMiddleware:
    """Servidor MCP mínimo que simula al Servidor 4 · Base de Datos (:8004/mcp)."""
    inventario_ficticio = [
        {"producto": "Aspirina", "principio_activo": "ácido acetilsalicílico", "sucursal": "Zona 1", "existencias": 40},
        {"producto": "Aspirina", "principio_activo": "ácido acetilsalicílico", "sucursal": "Zona 10", "existencias": 0},
        {"producto": "Ácido acetilsalicílico", "principio_activo": "ácido acetilsalicílico", "sucursal": "Zona 10", "existencias": 25},
        {"producto": "Acetaminofén", "principio_activo": "paracetamol", "sucursal": "Zona 1", "existencias": 80},
        {"producto": "Acetaminofén", "principio_activo": "paracetamol", "sucursal": "Zona 10", "existencias": 50},
        {"producto": "Ibuprofeno", "principio_activo": "ibuprofeno", "sucursal": "Zona 10", "existencias": 18},
        {"producto": "Antigripal", "principio_activo": "paracetamol + fenilefrina", "sucursal": "Zona 10", "existencias": 0},
        {"producto": "Jarabe para la tos", "principio_activo": "dextrometorfano", "sucursal": "Zona 10", "existencias": 12},
    ]

    bd_mcp = FastMCP(name="mock-base-datos", json_response=True, streamable_http_path="/mcp")

    @bd_mcp.tool()
    def listar_vistas() -> str:
        return json.dumps({"vistas": [{"nombre": "v_inventario_farmaceutico"}]})

    @bd_mcp.tool()
    def describir_vista(nombre: str) -> str:
        return json.dumps(
            {
                "vista": nombre,
                "columnas": [
                    {"nombre": "producto", "tipo": "text"},
                    {"nombre": "principio_activo", "tipo": "text"},
                    {"nombre": "sucursal", "tipo": "text"},
                    {"nombre": "existencias", "tipo": "integer"},
                ],
            }
        )

    @bd_mcp.tool()
    def consultar(sql: str, limite: int = 100) -> str:
        sql_low = sql.lower()
        filas = []
        for fila in inventario_ficticio:
            prod_low = fila["producto"].lower()
            suc_low = fila["sucursal"].lower()
            # Extraer patrones LIKE de la consulta SQL
            import re

            like_matches = re.findall(r"like\s+lower\('%([^']+)%'\)", sql_low)
            ok = True
            if like_matches:
                # Primer LIKE corresponde a producto; segundo (si existe) a sucursal
                if like_matches[0] not in prod_low:
                    ok = False
                if len(like_matches) > 1 and like_matches[1] not in suc_low:
                    ok = False
            if "existencias > 0" in sql_low and fila["existencias"] <= 0:
                ok = False
            if ok:
                filas.append(fila)
        return json.dumps({"filas": filas[:limite], "total": len(filas[:limite]), "sql": sql}, ensure_ascii=False)

    return SecurityMiddleware(bd_mcp.streamable_http_app())


class _UvicornThread:
    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self.config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self.thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=0.5)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.1)
        raise RuntimeError(f"El servidor en puerto {self.port} no inició a tiempo.")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)


@pytest.fixture(scope="module")
def servidores_activos():
    puerto_bd = _puerto_libre()
    puerto_med = _puerto_libre()
    os.environ["BD_MCP_URL"] = f"http://127.0.0.1:{puerto_bd}/mcp"
    os.environ["BD_INVENTARIO_VISTA"] = ""

    srv_bd = _UvicornThread(_crear_mock_bd_app(), puerto_bd)
    srv_med = _UvicornThread(crear_app_asgi(), puerto_med)
    srv_bd.start()
    srv_med.start()
    try:
        yield {
            "medicina_url": f"http://127.0.0.1:{puerto_med}/mcp",
            "medicina_health": f"http://127.0.0.1:{puerto_med}/health",
            "bd_url": f"http://127.0.0.1:{puerto_bd}/mcp",
        }
    finally:
        srv_med.stop()
        srv_bd.stop()


def _parse_tool_json(result: Any) -> dict[str, Any]:
    assert not getattr(result, "isError", False), f"La tool devolvió error: {result}"
    texto = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "text", None))
    return json.loads(texto)


# =============================================================================
# 1. PRUEBAS DE SEGURIDAD HTTP / JWT / ORIGIN (CAPA 2)
# =============================================================================


def test_rechaza_sin_token_401(servidores_activos):
    r = httpx.post(servidores_activos["medicina_url"], json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401


def test_rechaza_token_alterado_401(servidores_activos):
    token_malo = _firmar_jwt(secret="otro-secreto-incorrecto")
    r = httpx.post(
        servidores_activos["medicina_url"],
        headers={"Authorization": f"Bearer {token_malo}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert r.status_code == 401


def test_rechaza_token_expirado_401(servidores_activos):
    token_exp = _firmar_jwt(exp_delta=-60)
    r = httpx.post(
        servidores_activos["medicina_url"],
        headers={"Authorization": f"Bearer {token_exp}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert r.status_code == 401


def test_rechaza_rol_cliente_403(servidores_activos):
    token_cliente = _firmar_jwt(rol="cliente", sub="cliente15")
    r = httpx.post(
        servidores_activos["medicina_url"],
        headers={"Authorization": f"Bearer {token_cliente}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert r.status_code == 403


def test_rechaza_origin_no_autorizado_403(servidores_activos):
    token_ok = _firmar_jwt(rol="farmaceutico")
    r = httpx.post(
        servidores_activos["medicina_url"],
        headers={
            "Authorization": f"Bearer {token_ok}",
            "Origin": "https://atacante.evil.example",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert r.status_code == 403


def test_cors_preflight_mcp_inspector(servidores_activos):
    r = httpx.options(
        servidores_activos["medicina_url"],
        headers={"Origin": "http://localhost:6274"},
    )
    assert r.status_code == 204
    assert r.headers.get("access-control-allow-origin") == "http://localhost:6274"


# =============================================================================
# 2. DESCUBRIMIENTO MCP REAL (5 TOOLS, 3 RESOURCES, 2 PROMPTS)
# =============================================================================


@pytest.mark.asyncio
async def test_descubrimiento_capacidades_mcp(servidores_activos):
    token = _firmar_jwt(rol="gerente", sub="gerente")
    headers = {"Authorization": f"Bearer {token}", "Origin": "http://localhost:6274"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            tools = await session.list_tools()
            nombres_tools = {t.name for t in tools.tools}
            assert nombres_tools == {
                "diagnosticar",
                "recomendar_medicamento",
                "verificar_interacciones",
                "revisar_existencias",
                "sugerir_alternativa",
            }

            resources = await session.list_resources()
            uris_res = {str(res.uri) for res in resources.resources}
            assert "medicina://enfermedades" in uris_res
            assert "medicina://signos-alarma" in uris_res

            templates = await session.list_resource_templates()
            uris_tpl = {str(t.uriTemplate) for t in templates.resourceTemplates}
            assert "medicina://medicamentos/{principio_activo}" in uris_tpl

            prompts = await session.list_prompts()
            nombres_prompts = {p.name for p in prompts.prompts}
            assert nombres_prompts == {"consulta_paciente", "revisar_tratamiento"}


# =============================================================================
# 3. PRUEBAS DE INFERENCIA PROLOG, SEGURIDAD CLÍNICA Y VALIDACIONES
# =============================================================================


@pytest.mark.asyncio
async def test_diagnostico_y_justificacion_prolog(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            res = await session.call_tool(
                "diagnosticar",
                {
                    "sintomas": ["fiebre", "dolor de cuerpo", "congestión", "tos"],
                    "edad": 30,
                    "peso_kg": 68.0,
                    "embarazo": False,
                    "alergias": ["penicilina"],
                    "medicamentos_actuales": [],
                },
            )
            data = _parse_tool_json(res)
            assert data["debe_referir"] is False
            assert len(data["diagnosticos"]) >= 1
            top = data["diagnosticos"][0]
            assert top["enfermedad_id"] == "gripe"
            assert top["probabilidad"] == "alta"
            assert "justificacion_logica" in top and len(top["criterios_cumplidos"]) == 4


@pytest.mark.asyncio
async def test_diagnostico_enfermedad_marvel_y_signos_alarma(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            # Caso Marvel: Fiebre gamma
            res_gamma = await session.call_tool(
                "diagnosticar",
                {
                    "sintomas": ["piel verdosa", "irritabilidad", "fuerza descontrolada"],
                    "edad": 35,
                    "peso_kg": 90.0,
                },
            )
            data_gamma = _parse_tool_json(res_gamma)
            assert any(d["enfermedad_id"] == "fiebre_gamma" for d in data_gamma["diagnosticos"])
            assert data_gamma["debe_referir"] is True

            # Caso signo de alarma: dolor en el pecho + dificultad para respirar
            res_alarma = await session.call_tool(
                "diagnosticar",
                {
                    "sintomas": ["dolor en el pecho", "dificultad para respirar"],
                    "edad": 55,
                    "peso_kg": 78.0,
                },
            )
            data_alarma = _parse_tool_json(res_alarma)
            assert data_alarma["debe_referir"] is True
            assert data_alarma["referir_a"] == "emergencias"
            assert len(data_alarma["signos_alarma"]) >= 2

            # Recomendar ante signo de alarma -> NO recomienda y refiere
            res_rec_alarma = await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "dificultad para respirar",
                    "edad": 55,
                    "peso_kg": 78.0,
                },
            )
            data_rec_alarma = _parse_tool_json(res_rec_alarma)
            assert data_rec_alarma["debe_referir"] is True
            assert data_rec_alarma["referir_a"] == "emergencias"
            assert data_rec_alarma["medicamentos_seguros"] == []


@pytest.mark.asyncio
async def test_contraindicaciones_alergia_embarazo_edad_e_interacciones(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            # 1. Alergia a penicilina en faringitis bacteriana -> Amoxicilina descartada (reactividad cruzada)
            res_pen = await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "Faringitis bacteriana",
                    "edad": 28,
                    "peso_kg": 62.0,
                    "alergias": ["penicilina"],
                },
            )
            data_pen = _parse_tool_json(res_pen)
            seguros_ids = {m["medicamento_id"] for m in data_pen["medicamentos_seguros"]}
            desc_ids = {m["medicamento_id"] for m in data_pen["medicamentos_descartados"]}
            assert "amoxicilina" not in seguros_ids
            assert "amoxicilina" in desc_ids

            # 2. Embarazo + dolor de cabeza -> solo Acetaminofén seguro; AINEs/Aspirina descartados
            res_emb = await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "Dolor de cabeza",
                    "edad": 29,
                    "peso_kg": 64.0,
                    "embarazo": True,
                },
            )
            data_emb = _parse_tool_json(res_emb)
            seg_emb = {m["medicamento_id"] for m in data_emb["medicamentos_seguros"]}
            desc_emb = {m["medicamento_id"] for m in data_emb["medicamentos_descartados"]}
            assert seg_emb == {"acetaminofen"}
            assert {"aspirina", "acido_acetilsalicilico", "ibuprofeno"}.issubset(desc_emb)

            # 3. Niño de 8 años -> Aspirina (<16) e Ibuprofeno 400mg (<12) descartados; Acetaminofén con dosis por peso
            res_nino = await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "Dolor de cabeza",
                    "edad": 8,
                    "peso_kg": 25.0,
                },
            )
            data_nino = _parse_tool_json(res_nino)
            seg_nino = {m["medicamento_id"] for m in data_nino["medicamentos_seguros"]}
            assert seg_nino == {"acetaminofen"}
            assert "250-375 mg" in data_nino["medicamentos_seguros"][0]["dosis_referencia"]

            # 4. Interacciones medicamentosas
            res_int = await session.call_tool(
                "verificar_interacciones",
                {"medicamentos": ["Acetaminofén", "Antigripal", "Ibuprofeno", "Aspirina"]},
            )
            data_int = _parse_tool_json(res_int)
            assert data_int["hay_interacciones"] is True
            assert any(i["gravedad"] == "grave" for i in data_int["interacciones"])


@pytest.mark.asyncio
async def test_rechaza_entradas_fuera_de_rango(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            # Edad negativa
            res_edad = await session.call_tool(
                "diagnosticar",
                {"sintomas": ["fiebre"], "edad": -3, "peso_kg": 70.0},
            )
            assert res_edad.isError is True

            # Peso cero
            res_peso = await session.call_tool(
                "recomendar_medicamento",
                {"diagnostico": "Gripe", "edad": 30, "peso_kg": 0.0},
            )
            assert res_peso.isError is True

            # Embarazo en edad imposible
            res_emb = await session.call_tool(
                "diagnosticar",
                {"sintomas": ["fiebre"], "edad": 5, "peso_kg": 18.0, "embarazo": True},
            )
            assert res_emb.isError is True


# =============================================================================
# 4. ENCADENAMIENTO CON EXISTENCIAS POR MCP (SERVIDOR 4 MOCK) + ALTERNATIVAS
# =============================================================================


@pytest.mark.asyncio
async def test_encadenamiento_existencias_y_alternativas_via_mcp(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            # 1. Revisar existencias de Aspirina en Zona 10 -> 0 unidades
            res_stock = await session.call_tool(
                "revisar_existencias",
                {"medicamento": "Aspirina", "sucursal": "Zona 10"},
            )
            data_stock = _parse_tool_json(res_stock)
            assert data_stock["ok"] is True
            assert data_stock["hay_existencias"] is False
            assert data_stock["total_unidades"] == 0

            # 2. Revisar existencias de Acetaminofén en todas las sucursales
            res_todas = await session.call_tool(
                "revisar_existencias",
                {"medicamento": "Acetaminofén"},
            )
            data_todas = _parse_tool_json(res_todas)
            assert data_todas["ok"] is True
            assert data_todas["total_unidades"] == 130
            assert len(data_todas["existencias"]) == 2

            # 3. Sugerir alternativa para Aspirina en Zona 10 para paciente embarazada
            # Debe proponer únicamente Acetaminofén (con 50 unidades en Zona 10) y descartar AINEs
            res_alt = await session.call_tool(
                "sugerir_alternativa",
                {
                    "medicamento": "Aspirina",
                    "sucursal": "Zona 10",
                    "edad": 30,
                    "peso_kg": 65.0,
                    "embarazo": True,
                },
            )
            data_alt = _parse_tool_json(res_alt)
            disponibles = data_alt["alternativas_disponibles"]
            assert len(disponibles) == 1
            assert disponibles[0]["medicamento_id"] == "acetaminofen"
            assert disponibles[0]["existencias"] == 50
            descartadas_ids = {d["medicamento_id"] for d in data_alt["alternativas_descartadas_por_seguridad"]}
            assert "acido_acetilsalicilico" in descartadas_ids
            assert "ibuprofeno" in descartadas_ids


# =============================================================================
# 5. RESOURCES Y PROMPTS MCP
# =============================================================================


@pytest.mark.asyncio
async def test_resources_y_prompts_mcp(servidores_activos):
    token = _firmar_jwt(rol="farmaceutico")
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(servidores_activos["medicina_url"], headers=headers) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()

            # Resource medicina://enfermedades
            r_enf = await session.read_resource("medicina://enfermedades")
            enf_json = json.loads(r_enf.contents[0].text)
            assert len(enf_json["enfermedades"]) == 12

            # Resource plantilla medicina://medicamentos/{principio_activo}
            r_med = await session.read_resource("medicina://medicamentos/paracetamol")
            med_json = json.loads(r_med.contents[0].text)
            assert med_json["encontrado"] is True
            assert med_json["medicamento_id"] == "acetaminofen"
            assert med_json["requiere_receta"] is False

            # Resource medicina://signos-alarma
            r_sa = await session.read_resource("medicina://signos-alarma")
            sa_json = json.loads(r_sa.contents[0].text)
            assert len(sa_json["signos_alarma"]) >= 10

            # Prompts
            p1 = await session.get_prompt(
                "consulta_paciente",
                {"sintomas": "fiebre y dolor de cuerpo", "edad": "30", "sucursal": "Zona 10"},
            )
            assert "diagnosticar" in p1.messages[0].content.text
            assert "sugerir_alternativa" in p1.messages[0].content.text

            p2 = await session.get_prompt(
                "revisar_tratamiento",
                {"medicamentos_actuales": "Aspirina, Ibuprofeno"},
            )
            assert "verificar_interacciones" in p2.messages[0].content.text
