from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
import papermill as pm
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fase2.limpieza.limpiador import (
    generar_reporte_markdown,
    limpiar_dataset,
    limpiar_directorio_csv,
)


def _cargar_tablas_desde_bd(db_url: str) -> dict[str, pd.DataFrame]:
    """Lee las 5 tablas base desde PostgreSQL para validar Módulo 9 sobre DB_URL."""
    consultas = {
        "sucursal": "SELECT * FROM sucursal;",
        "producto": """
            SELECT p.*, l.nombre AS laboratorio
            FROM producto p
            LEFT JOIN laboratorio l ON l.laboratorio_id = p.laboratorio_id;
        """,
        "cliente": "SELECT * FROM cliente;",
        "detalle_venta": "SELECT * FROM detalle_venta;",
        "venta": "SELECT * FROM venta;",
    }
    tablas: dict[str, pd.DataFrame] = {}
    with psycopg.connect(db_url) as conn:
        for nombre, sql in consultas.items():
            with conn.cursor() as cur:
                cur.execute(sql)
                cols = [desc[0] for desc in cur.description]
                rows = cur.fetchall()
            tablas[nombre] = pd.DataFrame(rows, columns=cols)
    return tablas


def ejecutar_limpieza(db_url: str, csv_input: str | None, salida_dir: Path) -> float:
    t0 = time.perf_counter()
    print("\n" + "=" * 70)
    print("[1/4] MÓDULO 9 · Limpieza y validación de calidad de datos")
    print("=" * 70)

    limpieza_out = salida_dir / "limpieza"
    limpieza_out.mkdir(parents=True, exist_ok=True)

    if csv_input:
        print(f"-> Limpiando CSVs desde: {csv_input}")
        reporte = limpiar_directorio_csv(csv_input, limpieza_out)
    else:
        print("-> Validando tablas directamente desde DB_URL...")
        tablas = _cargar_tablas_desde_bd(db_url)
        _, reporte = limpiar_dataset(tablas)
        (limpieza_out / "reporte_limpieza.json").write_text(
            json.dumps(reporte, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (limpieza_out / "reporte_limpieza.md").write_text(
            generar_reporte_markdown(reporte), encoding="utf-8"
        )

    print(generar_reporte_markdown(reporte))
    duracion = time.perf_counter() - t0
    print(f"[OK] Módulo 9 completado en {duracion:.2f}s")
    return duracion


def ejecutar_notebook(
    paso: str,
    nb_entrada: Path,
    nb_salida: Path,
    parametros: dict[str, Any] | None = None,
    export_html: bool = False,
) -> float:
    t0 = time.perf_counter()
    print("\n" + "=" * 70)
    print(f"{paso} · {nb_entrada.name}")
    print("=" * 70)

    if not nb_entrada.exists():
        raise FileNotFoundError(f"No se encontró el notebook: {nb_entrada}")

    nb_salida.parent.mkdir(parents=True, exist_ok=True)
    pm.execute_notebook(
        input_path=str(nb_entrada),
        output_path=str(nb_salida),
        parameters=parametros or {},
        cwd=str(ROOT),
    )

    if export_html:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "jupyter",
                "nbconvert",
                "--to",
                "html",
                str(nb_salida),
                "--output-dir",
                str(nb_salida.parent),
            ],
            check=False,
        )

    duracion = time.perf_counter() - t0
    print(f"[OK] {nb_entrada.name} ejecutado en {duracion:.2f}s -> {nb_salida}")
    return duracion


def verificar_artefactos_marketing() -> None:
    esperados = [
        ROOT / "models" / "abandono" / "modelo_abandono.onnx",
        ROOT / "models" / "abandono" / "metrics.json",
        ROOT / "models" / "reglas" / "reglas.json",
        ROOT / "models" / "reglas" / "metrics.json",
    ]
    faltantes = [str(p) for p in esperados if not p.exists() or p.stat().st_size == 0]
    if faltantes:
        raise RuntimeError(f"Faltan artefactos para Marketing en models/: {faltantes}")

    print("\nArtefactos verificados para Tarjeta de Marketing:")
    for p in esperados:
        print(f"  - {p.relative_to(ROOT)} ({p.stat().st_size:,} bytes)")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Pipeline parametrizado completo de Fase 2 (Limpieza + M10 + M11 + M12)."
    )
    parser.add_argument(
        "--db-url",
        default=os.getenv("DB_URL", ""),
        help="Cadena de conexión PostgreSQL",
    )
    parser.add_argument(
        "--csv-input",
        default=None,
        help="Carpeta opcional con CSVs crudos para Módulo 9",
    )
    parser.add_argument(
        "--output-dir",
        default="fase2/salidas",
        help="Carpeta para notebooks ejecutados y reportes",
    )
    parser.add_argument(
        "--export-html",
        action="store_true",
        help="Exportar también los notebooks ejecutados a HTML",
    )

    # Parámetros M10 (Pronóstico)
    parser.add_argument(
        "--fecha-corte",
        default=os.getenv("FECHA_CORTE", ""),
        help="Fecha de corte temporal (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--horizonte-semanas",
        type=int,
        default=int(os.getenv("HORIZONTE_SEMANAS", "4")),
    )
    parser.add_argument(
        "--modelo-regresion", default=os.getenv("MODELO_REGRESION", "auto")
    )

    # Parámetros M11 (Abandono)
    parser.add_argument(
        "--modelo-clasificador",
        default=os.getenv("MODELO", ""),
        help="Clasificador M11 (vacío=auto)",
    )
    parser.add_argument(
        "--umbral",
        default=os.getenv("UMBRAL", ""),
        help="Umbral de abandono M11 (vacío=auto por costo)",
    )
    parser.add_argument("--horizonte-dias", default=os.getenv("HORIZONTE_DIAS", ""))

    # Parámetros M12 (Reglas de asociación)
    parser.add_argument(
        "--algoritmo-reglas", default=os.getenv("ALGORITMO", "fpgrowth")
    )
    parser.add_argument(
        "--min-soporte", type=float, default=float(os.getenv("MIN_SOPORTE", "0.01"))
    )
    parser.add_argument(
        "--min-confianza", type=float, default=float(os.getenv("MIN_CONFIANZA", "0.20"))
    )
    parser.add_argument(
        "--min-lift", type=float, default=float(os.getenv("MIN_LIFT", "1.0"))
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    args = parse_args(argv)

    if not args.db_url:
        raise SystemExit(
            "Error: Debes definir --db-url o la variable de entorno DB_URL."
        )

    salida_dir = (
        (ROOT / args.output_dir)
        if not Path(args.output_dir).is_absolute()
        else Path(args.output_dir)
    )
    nb_dir = ROOT / "fase2" / "notebooks"

    # Configurar variables de entorno compartidas (clave para M11 abandono.ipynb)
    os.environ["DB_URL"] = args.db_url
    if args.modelo_clasificador:
        os.environ["MODELO"] = args.modelo_clasificador
    if args.umbral:
        os.environ["UMBRAL"] = str(args.umbral)
    if args.horizonte_dias:
        os.environ["HORIZONTE_DIAS"] = str(args.horizonte_dias)

    inicio_total = time.perf_counter()
    tiempos: dict[str, float] = {}

    # 1. Módulo 9: Limpieza
    tiempos["M9_limpieza"] = ejecutar_limpieza(args.db_url, args.csv_input, salida_dir)

    # 2. Módulo 10: Quiebres y Pronóstico
    tiempos["M10_pronostico"] = ejecutar_notebook(
        paso="[2/4] MÓDULO 10 · Quiebres y Pronóstico",
        nb_entrada=nb_dir / "pronostico.ipynb",
        nb_salida=salida_dir / "pronostico_ejecutado.ipynb",
        parametros={
            "DB_URL": args.db_url,
            "FECHA_CORTE": args.fecha_corte,
            "HORIZONTE_SEMANAS": args.horizonte_semanas,
            "MODELO_REGRESION": args.modelo_regresion,
            "SALIDA_DIR": str(salida_dir / "pronostico"),
        },
        export_html=args.export_html,
    )

    # 3. Módulo 11: Clasificador de Abandono (lee parámetros desde os.environ)
    tiempos["M11_abandono"] = ejecutar_notebook(
        paso="[3/4] MÓDULO 11 · Clasificador de Abandono (ONNX)",
        nb_entrada=nb_dir / "abandono.ipynb",
        nb_salida=salida_dir / "abandono_ejecutado.ipynb",
        parametros={},
        export_html=args.export_html,
    )

    # 4. Módulo 12: Reglas de Asociación (JSON)
    tiempos["M12_reglas"] = ejecutar_notebook(
        paso="[4/4] MÓDULO 12 · Reglas de Asociación (JSON)",
        nb_entrada=nb_dir / "reglas_asociacion.ipynb",
        nb_salida=salida_dir / "reglas_asociacion_ejecutado.ipynb",
        parametros={
            "DB_URL": args.db_url,
            "ALGORITMO": args.algoritmo_reglas,
            "MIN_SOPORTE": args.min_soporte,
            "MIN_CONFIANZA": args.min_confianza,
            "MIN_LIFT": args.min_lift,
            "FECHA_CORTE": args.fecha_corte,
            "DIRECTORIO_SALIDA": "models/reglas",
        },
        export_html=args.export_html,
    )

    # 5. Validar artefactos regenerados para Marketing
    verificar_artefactos_marketing()

    total = time.perf_counter() - inicio_total
    print("\n" + "=" * 70)
    print(f"PIPELINE COMPLETO EXITOSO en {total:.2f}s ({total / 60:.2f} min)")
    for k, v in tiempos.items():
        print(f"  - {k}: {v:.2f}s")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
