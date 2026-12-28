"""Módulo 8 · Evaluación automatizada del agente Robotín (HU-15)."""

from __future__ import annotations

from typing import Any

__all__ = [
    "DEFAULT_DATASET_PATH",
    "DEFAULT_RESULTS_DIR",
    "CaseEvaluationResult",
    "calcular_metricas",
    "cargar_dataset",
    "ejecutar_evaluacion",
    "evaluar_caso",
    "generar_reporte_json",
    "generar_reporte_markdown",
    "validar_dataset",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from robotin.evaluacion import evaluar_agente

        return getattr(evaluar_agente, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
