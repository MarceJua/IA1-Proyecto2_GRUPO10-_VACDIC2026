"""Servidor 1 MCP · Tarjeta de Medicina (Python + SWI-Prolog vía janus).

Puerto fijo: :8001/mcp (Streamable HTTP)
Roles permitidos: farmaceutico y gerente (validado en Capa 2 por JWT HS256).

Capacidades MCP (PR2.pdf · Módulo 2):
- 5 Tools:
  1. diagnosticar
  2. recomendar_medicamento
  3. verificar_interacciones
  4. revisar_existencias
  5. sugerir_alternativa
- 3 Resources:
  1. medicina://enfermedades
  2. medicina://medicamentos/{principio_activo}
  3. medicina://signos-alarma
- 2 Prompts:
  1. consulta_paciente
  2. revisar_tratamiento
"""

from __future__ import annotations

import json
import os
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.prompts import base

from auth import SecurityMiddleware
from bd_client import consultar_existencias_mcp
from prolog_engine import (
    consultar_alternativas,
    consultar_diagnostico,
    consultar_interacciones,
    consultar_recomendacion,
    obtener_enfermedades,
    obtener_ficha_medicamento,
    obtener_signos_alarma,
)

AVISO_MEDICO = (
    "Aviso: esta herramienta tiene fines académicos y de apoyo al farmacéutico; "
    "no sustituye la evaluación ni la prescripción de un profesional de la salud."
)


def _json_str(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def crear_servidor_mcp() -> FastMCP:
    """Construye y registra todas las tools, resources y prompts del Servidor de Medicina."""
    mcp = FastMCP(
        name="medicina",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8001")),
        instructions=(
            "Tarjeta de Medicina de Robotín (Python + SWI-Prolog janus). "
            "Apoya al farmacéutico y al gerente con diagnóstico basado en reglas Prolog, "
            "verificación de contraindicaciones e interacciones, signos de alarma, "
            "consulta de existencias por MCP al servidor de Base de Datos y sugerencia de alternativas."
        ),
        json_response=True,
        streamable_http_path="/mcp",
    )

    # =========================================================================
    # 5 TOOLS OBLIGATORIAS
    # =========================================================================

    @mcp.tool()
    def diagnosticar(
        sintomas: list[str],
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> str:
        """Consulta el motor SWI-Prolog para obtener diagnósticos compatibles con su nivel de
        probabilidad, criterios cumplidos, justificación lógica, signos de alarma detectados
        y si se debe referir al médico o a emergencias.
        """
        resultado = consultar_diagnostico(
            sintomas=sintomas,
            edad=edad,
            peso_kg=peso_kg,
            embarazo=embarazo,
            alergias=alergias or [],
            medicamentos_actuales=medicamentos_actuales or [],
        )
        resultado["aviso"] = AVISO_MEDICO
        return _json_str(resultado)

    @mcp.tool()
    def recomendar_medicamento(
        diagnostico: str,
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> str:
        """Devuelve medicamentos seguros para el paciente según reglas Prolog (con dosis de
        referencia del catálogo) y los descartados con su motivo (contraindicación, alergia,
        interacción o edad). Si hay signo de alarma, no recomienda y refiere.
        """
        resultado = consultar_recomendacion(
            diagnostico=diagnostico,
            edad=edad,
            peso_kg=peso_kg,
            embarazo=embarazo,
            alergias=alergias or [],
            medicamentos_actuales=medicamentos_actuales or [],
        )
        resultado["aviso"] = AVISO_MEDICO
        return _json_str(resultado)

    @mcp.tool()
    def verificar_interacciones(medicamentos: list[str]) -> str:
        """Consulta en Prolog cada par de medicamentos que interactúa, indicando su gravedad
        (grave, moderada o leve) y la explicación clínica.
        """
        resultado = consultar_interacciones(medicamentos=medicamentos)
        resultado["aviso"] = AVISO_MEDICO
        return _json_str(resultado)

    @mcp.tool()
    async def revisar_existencias(
        medicamento: str,
        sucursal: str | None = None,
    ) -> str:
        """Consulta por MCP al Servidor 4 (Base de Datos) las unidades disponibles de un
        medicamento en la sucursal indicada o, si se omite, en todas las sucursales con existencias.
        """
        if not isinstance(medicamento, str) or not medicamento.strip():
            raise ValueError("Debe proporcionar el nombre del medicamento a consultar.")
        resultado = await consultar_existencias_mcp(
            medicamento=medicamento,
            sucursal=sucursal,
        )
        return _json_str(resultado)

    @mcp.tool()
    async def sugerir_alternativa(
        medicamento: str,
        sucursal: str,
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> str:
        """Propone medicamentos equivalentes (mismo principio activo, genérico u otra opción
        terapéutica) evaluados en Prolog como seguros para el paciente y verifica que tengan
        existencias en la sucursal indicada mediante el Servidor 4 (Base de Datos).
        """
        if not isinstance(sucursal, str) or not sucursal.strip():
            raise ValueError("Debe indicar la sucursal donde buscar existencias de las alternativas.")

        evaluacion = consultar_alternativas(
            medicamento=medicamento,
            edad=edad,
            peso_kg=peso_kg,
            embarazo=embarazo,
            alergias=alergias or [],
            medicamentos_actuales=medicamentos_actuales or [],
        )

        alternativas_con_stock: list[dict[str, Any]] = []
        alternativas_sin_stock: list[dict[str, Any]] = []
        errores_bd: list[str] = []

        for alt in evaluacion.get("alternativas_seguras", []):
            stock_res = await consultar_existencias_mcp(
                medicamento=alt["nombre"],
                sucursal=sucursal,
            )
            if not stock_res.get("ok"):
                errores_bd.append(f"{alt['nombre']}: {stock_res.get('error', 'error de BD')}")
                continue

            unidades = stock_res.get("total_unidades", 0)
            alt_enriquecida = {
                **alt,
                "sucursal": sucursal,
                "existencias": unidades,
                "disponible_en_sucursal": unidades > 0,
            }
            if unidades > 0:
                alternativas_con_stock.append(alt_enriquecida)
            else:
                alternativas_sin_stock.append(alt_enriquecida)

        salida = {
            "medicamento_original": evaluacion.get("medicamento_original", medicamento),
            "sucursal": sucursal,
            "encontrado_en_kb": evaluacion.get("encontrado", False),
            "alternativas_disponibles": alternativas_con_stock,
            "alternativas_seguras_sin_existencias": alternativas_sin_stock,
            "alternativas_descartadas_por_seguridad": evaluacion.get("alternativas_descartadas", []),
            "errores_consulta_bd": errores_bd,
            "aviso": AVISO_MEDICO,
        }
        return _json_str(salida)

    # =========================================================================
    # 3 RESOURCES OBLIGATORIOS (2 ESTÁTICOS + 1 PLANTILLA)
    # =========================================================================

    @mcp.resource("medicina://enfermedades")
    def recurso_enfermedades() -> str:
        """Enfermedades de la base de conocimiento Prolog con sus criterios de diagnóstico y exclusión."""
        return _json_str({"enfermedades": obtener_enfermedades()})

    @mcp.resource("medicina://medicamentos/{principio_activo}")
    def recurso_ficha_medicamento(principio_activo: str) -> str:
        """Ficha del medicamento: indicaciones, contraindicaciones, interacciones, dosis y receta."""
        return _json_str(obtener_ficha_medicamento(principio_activo))

    @mcp.resource("medicina://signos-alarma")
    def recurso_signos_alarma() -> str:
        """Signos de alarma y nivel de referencia obligatorio (médico o emergencias)."""
        return _json_str({"signos_alarma": obtener_signos_alarma()})

    # =========================================================================
    # 2 PROMPTS OBLIGATORIOS
    # =========================================================================

    @mcp.prompt()
    def consulta_paciente(sintomas: str, edad: str, sucursal: str) -> list[base.Message]:
        """Plantilla que guía al modelo para encadenar diagnosticar, recomendar_medicamento,
        revisar_existencias y, si hace falta, sugerir_alternativa, cerrando con aviso profesional.
        """
        return [
            base.UserMessage(
                content=(
                    f"Atiende la siguiente consulta clínica para un paciente de {edad} años "
                    f"en la sucursal {sucursal} que presenta los síntomas: {sintomas}.\n\n"
                    "Sigue estrictamente este flujo encadenando las herramientas de Medicina:\n"
                    "1. Llama primero a `diagnosticar` con los síntomas y datos del paciente "
                    "(si falta peso, alergias o medicamentos actuales, pregunta o aclara los supuestos).\n"
                    "2. Si existen signos de alarma, NO recomiendes medicamentos y refiere de inmediato "
                    "a emergencias o al médico según corresponda.\n"
                    "3. Si no hay signos de alarma, llama a `recomendar_medicamento` con el diagnóstico "
                    "más probable y explica los medicamentos seguros y los descartados con su motivo.\n"
                    "4. Llama a `revisar_existencias` para verificar disponibilidad en la sucursal "
                    f"'{sucursal}'.\n"
                    "5. Si no hay existencias del medicamento elegido en esa sucursal, llama a "
                    "`sugerir_alternativa` para proponer un equivalente seguro con stock disponible.\n"
                    "6. Cierra siempre indicando que esta orientación no sustituye la evaluación ni "
                    "la prescripción de un profesional de la salud."
                )
            )
        ]

    @mcp.prompt()
    def revisar_tratamiento(medicamentos_actuales: str) -> list[base.Message]:
        """Plantilla para revisar el tratamiento actual de un paciente con
        verificar_interacciones y explicar los riesgos encontrados.
        """
        return [
            base.UserMessage(
                content=(
                    f"Revisa el tratamiento actual del paciente compuesto por: {medicamentos_actuales}.\n\n"
                    "Instrucciones:\n"
                    "1. Llama a la herramienta `verificar_interacciones` pasando la lista completa de medicamentos.\n"
                    "2. Presenta cada par de medicamentos que interactúa indicando claramente su gravedad "
                    "(grave, moderada o leve) y la explicación clínica.\n"
                    "3. Si existe alguna interacción grave, destaca la alerta y recomienda consultar "
                    "con el médico prescriptor antes de continuar o modificar el tratamiento.\n"
                    "4. Cierra con el aviso de que esta revisión no sustituye el criterio médico."
                )
            )
        ]

    return mcp


def crear_app_asgi() -> SecurityMiddleware:
    mcp_server = crear_servidor_mcp()
    return SecurityMiddleware(mcp_server.streamable_http_app())


app = crear_app_asgi()


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8001"))
    uvicorn.run(app, host=host, port=port)
