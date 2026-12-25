"""Puente entre Python y SWI-Prolog vía janus_swi.

Toda la lógica médica (diagnóstico, signos de alarma, contraindicaciones,
alergias, interacciones y alternativas terapéuticas) reside en conocimiento.pl.
Este módulo únicamente valida rangos de entrada, normaliza cadenas a átomos
Prolog y traduce las respuestas de janus a diccionarios Python limpios.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from pathlib import Path
from typing import Any

import janus_swi as janus

KB_PATH = Path(__file__).resolve().parent / "conocimiento.pl"

_LOCK = threading.RLock()
_LOADED = False


def normalizar_atomo(texto: str) -> str:
    """Convierte texto libre en español a un átomo Prolog seguro (snake_case ASCII)."""
    if not isinstance(texto, str):
        raise ValueError("El valor debe ser una cadena de texto.")
    limpio = texto.strip().lower()
    limpio = unicodedata.normalize("NFKD", limpio)
    limpio = "".join(c for c in limpio if not unicodedata.combining(c))
    limpio = re.sub(r"[^a-z0-9]+", "_", limpio)
    limpio = limpio.strip("_")
    return limpio


def normalizar_lista(items: list[str] | None) -> list[str]:
    if not items:
        return []
    resultado: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        atomo = normalizar_atomo(item)
        if atomo:
            resultado.append(atomo)
    return resultado


def validar_datos_paciente(
    edad: int,
    peso_kg: float,
    embarazo: bool = False,
) -> None:
    """Valida rangos fisiológicos y rechaza entradas fuera de rango con mensaje claro."""
    if isinstance(edad, bool) or not isinstance(edad, int):
        raise ValueError("La edad debe ser un número entero en años (0 a 120).")
    if edad < 0 or edad > 120:
        raise ValueError(f"Edad fuera de rango ({edad}): debe estar entre 0 y 120 años.")

    if isinstance(peso_kg, bool) or not isinstance(peso_kg, (int, float)):
        raise ValueError("El peso_kg debe ser un número decimal positivo (1 a 350 kg).")
    if peso_kg <= 0 or peso_kg > 350:
        raise ValueError(f"Peso fuera de rango ({peso_kg} kg): debe ser mayor a 0 y menor o igual a 350 kg.")

    if not isinstance(embarazo, bool):
        raise ValueError("El parámetro embarazo debe ser un valor booleano (true o false).")
    if embarazo and (edad < 10 or edad > 60):
        raise ValueError(
            f"Combinación inconsistente: embarazo=true con edad={edad} años "
            "(rango fisiológico esperado: 10 a 60 años)."
        )


def _limpiar_valor_janus(valor: Any) -> Any:
    """Convierte átomos 'true'/'false' y estructuras de janus a tipos Python nativos."""
    if isinstance(valor, dict):
        return {k: _limpiar_valor_janus(v) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_limpiar_valor_janus(v) for v in valor]
    if valor == "true":
        return True
    if valor == "false":
        return False
    return valor


def _asegurar_cargado() -> None:
    global _LOADED
    with _LOCK:
        if not _LOADED:
            if not KB_PATH.exists():
                raise FileNotFoundError(f"No se encontró la base de conocimiento Prolog: {KB_PATH}")
            janus.consult(str(KB_PATH))
            _LOADED = True


def _bool_a_atomo(valor: bool) -> str:
    return "true" if valor else "false"


def consultar_diagnostico(
    sintomas: list[str],
    edad: int,
    peso_kg: float,
    embarazo: bool = False,
    alergias: list[str] | None = None,
    medicamentos_actuales: list[str] | None = None,
) -> dict[str, Any]:
    validar_datos_paciente(edad=edad, peso_kg=peso_kg, embarazo=embarazo)
    if not isinstance(sintomas, list) or len(normalizar_lista(sintomas)) == 0:
        raise ValueError("Debe proporcionar al menos un síntoma en la lista 'sintomas'.")

    sintomas_norm = normalizar_lista(sintomas)
    alergias_norm = normalizar_lista(alergias)
    meds_norm = normalizar_lista(medicamentos_actuales)

    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once(
            "medicina_kb:evaluar_diagnosticos(S, E, P, Emb, Al, Meds, R)",
            {
                "S": sintomas_norm,
                "E": int(edad),
                "P": float(peso_kg),
                "Emb": _bool_a_atomo(embarazo),
                "Al": alergias_norm,
                "Meds": meds_norm,
            },
        )
    if not res or not res.get("truth"):
        raise RuntimeError("El motor Prolog no pudo evaluar el diagnóstico.")
    return _limpiar_valor_janus(res["R"])


def consultar_recomendacion(
    diagnostico: str,
    edad: int,
    peso_kg: float,
    embarazo: bool = False,
    alergias: list[str] | None = None,
    medicamentos_actuales: list[str] | None = None,
) -> dict[str, Any]:
    validar_datos_paciente(edad=edad, peso_kg=peso_kg, embarazo=embarazo)
    if not isinstance(diagnostico, str) or not diagnostico.strip():
        raise ValueError("Debe proporcionar un diagnóstico válido en texto.")

    diag_norm = normalizar_atomo(diagnostico)
    alergias_norm = normalizar_lista(alergias)
    meds_norm = normalizar_lista(medicamentos_actuales)

    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once(
            "medicina_kb:evaluar_recomendacion(D, E, P, Emb, Al, Meds, R)",
            {
                "D": diag_norm,
                "E": int(edad),
                "P": float(peso_kg),
                "Emb": _bool_a_atomo(embarazo),
                "Al": alergias_norm,
                "Meds": meds_norm,
            },
        )
    if not res or not res.get("truth"):
        raise RuntimeError("El motor Prolog no pudo evaluar la recomendación.")
    return _limpiar_valor_janus(res["R"])


def consultar_interacciones(medicamentos: list[str]) -> dict[str, Any]:
    if not isinstance(medicamentos, list) or len(normalizar_lista(medicamentos)) < 2:
        raise ValueError("Debe proporcionar al menos dos medicamentos para verificar interacciones.")

    meds_norm = normalizar_lista(medicamentos)
    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once(
            "medicina_kb:evaluar_interacciones(Meds, R)",
            {"Meds": meds_norm},
        )
    if not res or not res.get("truth"):
        raise RuntimeError("El motor Prolog no pudo verificar interacciones.")
    return _limpiar_valor_janus(res["R"])


def consultar_alternativas(
    medicamento: str,
    edad: int,
    peso_kg: float,
    embarazo: bool = False,
    alergias: list[str] | None = None,
    medicamentos_actuales: list[str] | None = None,
) -> dict[str, Any]:
    validar_datos_paciente(edad=edad, peso_kg=peso_kg, embarazo=embarazo)
    if not isinstance(medicamento, str) or not medicamento.strip():
        raise ValueError("Debe indicar el nombre del medicamento original.")

    med_norm = normalizar_atomo(medicamento)
    alergias_norm = normalizar_lista(alergias)
    meds_norm = normalizar_lista(medicamentos_actuales)

    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once(
            "medicina_kb:evaluar_alternativas(M, E, P, Emb, Al, Meds, R)",
            {
                "M": med_norm,
                "E": int(edad),
                "P": float(peso_kg),
                "Emb": _bool_a_atomo(embarazo),
                "Al": alergias_norm,
                "Meds": meds_norm,
            },
        )
    if not res or not res.get("truth"):
        raise RuntimeError("El motor Prolog no pudo evaluar alternativas.")
    return _limpiar_valor_janus(res["R"])


def obtener_enfermedades() -> list[dict[str, Any]]:
    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once("medicina_kb:listar_enfermedades(L)")
    if not res or not res.get("truth"):
        raise RuntimeError("No se pudo listar las enfermedades desde Prolog.")
    return _limpiar_valor_janus(res["L"])


def obtener_ficha_medicamento(principio_activo: str) -> dict[str, Any]:
    if not isinstance(principio_activo, str) or not principio_activo.strip():
        raise ValueError("Debe indicar un principio activo o medicamento.")
    clave = normalizar_atomo(principio_activo)
    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once("medicina_kb:ficha_medicamento(K, R)", {"K": clave})
    if not res or not res.get("truth"):
        raise RuntimeError("No se pudo consultar la ficha del medicamento en Prolog.")
    return _limpiar_valor_janus(res["R"])


def obtener_signos_alarma() -> list[dict[str, Any]]:
    _asegurar_cargado()
    with _LOCK:
        res = janus.query_once("medicina_kb:listar_signos_alarma(L)")
    if not res or not res.get("truth"):
        raise RuntimeError("No se pudieron listar los signos de alarma desde Prolog.")
    return _limpiar_valor_janus(res["L"])
