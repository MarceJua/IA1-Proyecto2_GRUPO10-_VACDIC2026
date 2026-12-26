# Módulo 12 · Reglas de Asociación y Recomendación de Productos Relacionados

- **Responsable:** Integrante 1 · Conocimiento
- **Salida / Artefactos:** `models/reglas/reglas.json` y `models/reglas/metrics.json`
- **Consumidor en Fase 1:** Servidor 3 · Marketing (TypeScript, tool `productos_relacionados` y resource `marketing://reglas-asociacion`)

## Ejecutar (desde la raíz del repositorio)

```bash
pip install -r fase2/reglas/requirements.txt
export DB_URL="postgresql+psycopg://robotin_gerente:<clave>@localhost:5433/farmacia"
mkdir -p fase2/salidas
python -m papermill fase2/notebooks/reglas_asociacion.ipynb fase2/salidas/reglas_asociacion.ipynb
python -m nbconvert --to html fase2/salidas/reglas_asociacion.ipynb
```

En PowerShell:
```powershell
$env:DB_URL = "postgresql+psycopg://robotin_gerente:gerente_dev_pass@localhost:5433/farmacia"
python -m fase2.reglas.reglas
```

## Parámetros (variables de entorno)

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `DB_URL` | obligatoria | Cadena SQLAlchemy a la base `farmacia` |
| `ALGORITMO` | `fpgrowth` | Algoritmo de minado: `fpgrowth` o `apriori` |
| `NIVEL_CANASTA` | `producto` | Nivel de canasta: `producto`, `principio_activo` o `categoria` |
| `MIN_SOPORTE` | `0.01` | Soporte mínimo para conjuntos frecuentes |
| `MIN_CONFIANZA` | `0.20` | Confianza mínima para reglas de asociación |
| `MIN_LIFT` | `1.0` | Filtro estricto (`lift > MIN_LIFT`, descarta `lift <= 1`) |
| `SEMANAS_PRUEBA` | `8` | Ventana temporal final para evaluar `HitRate@K` |
| `FECHA_CORTE` | automática | Fecha fija `YYYY-MM-DD` para el corte temporal (opcional) |
| `TOP_K` | `5` | Número de recomendaciones evaluadas (`@5`) |
| `DIRECTORIO_SALIDA` | `models/reglas` | Carpeta destino para `reglas.json` y `metrics.json` |

## Contrato JSON para la Tarjeta de Marketing (TypeScript)

- **`models/reglas/reglas.json`**:
  - `version_formato`, `fecha_generacion`, `fecha_corte`, `algoritmo`, `nivel_canasta`, `parametros`, `aviso`
  - `reglas`: lista ordenada por `lift` descendente con `antecedentes`, `consecuentes`, `soporte`, `confianza`, `lift`, `requiere_receta`, `disponible`, `permitida_para_cliente` y `consecuentes_detalle`.
  - `productos_relacionados_index`: índice por nombre de producto con dos listas prefiltradas (`todos` y `cliente_seguro`, donde `cliente_seguro` excluye estrictamente productos con receta o sin existencias).
  - `combos_propuestos` (≥ 3 combos/acomodos con lift y margen) y `regla_sorprendente`.
- **`models/reglas/metrics.json`**:
  - `archivo_reglas`, `fecha_corte`, `parametros`, `resumen_canastas`, `reglas_minadas`, `evaluacion_temporal` (`hit_rate_reglas` vs `hit_rate_linea_base` `@5`), `sensibilidad_parametros`, `combos_propuestos` y `regla_sorprendente`.
