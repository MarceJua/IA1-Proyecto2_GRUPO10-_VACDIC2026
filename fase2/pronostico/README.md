# Módulo 10 · Análisis de quiebres, pronóstico de demanda y decisiones de BI

Implementación reutilizable y parametrizada (cero hardcoding) para el esquema `farmacia`:
1. Extracción y limpieza semanal por `(producto_id, sucursal_id)` y agregados por categoría/región.
2. Detección estadística de quiebres (media móvil pasada de 4 semanas + z-score + cambio porcentual) y explicación automática mediante joins con tablas de contexto (`reporte_epidemiologico`, `abastecimiento`/`inventario`/`laboratorio`, `promocion`, `evento_sucursal`).
3. Ingeniería de variables estrictamente sin fuga de datos (`lag_1`, `lag_2`, `lag_4`, `ma_4`, estacionalidad `sin`/`cos`, promociones, casos IRA, stock/desabasto, eventos de sucursal).
4. Validación estrictamente temporal comparando `Ridge`, `RandomForestRegressor` y `GradientBoostingRegressor` frente a líneas base ingenuas (MAE y RMSE).
5. Pronóstico recursivo a `HORIZONTE_SEMANAS` semanas, tabla de compras con stock de seguridad y decisiones dinámicas de precio/promoción.

## Ejecutar (desde la raíz del repositorio)

### 1. Instalar dependencias
```bash
pip install -r fase2/pronostico/requirements.txt
```

### 2. Ejecutar el módulo por línea de comandos
```bash
export DB_URL="postgresql+psycopg://postgres:postgres@localhost:5433/farmacia"
python -m fase2.pronostico.pronostico
```

### 3. Ejecutar el notebook parametrizado con `papermill`
```bash
mkdir -p fase2/salidas
python -m papermill fase2/notebooks/pronostico.ipynb fase2/salidas/pronostico.ipynb \
  -p DB_URL "postgresql+psycopg://postgres:postgres@localhost:5433/farmacia" \
  -p HORIZONTE_SEMANAS 4 \
  -p MODELO_REGRESION "auto" \
  -p SALIDA_DIR "fase2/salidas/pronostico"
python -m nbconvert --to html fase2/salidas/pronostico.ipynb
```

## Parámetros configurables

| Parámetro / Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `DB_URL` | obligatoria | Cadena SQLAlchemy a PostgreSQL con esquema `farmacia` |
| `FECHA_CORTE` | `""` (automática) | Fecha `YYYY-MM-DD` de inicio de la ventana de validación temporal |
| `HORIZONTE_SEMANAS` | `4` | Semanas de evaluación temporal y pronóstico futuro |
| `MODELO_REGRESION` | `"auto"` | `"auto"`, `"ridge"`, `"random_forest"` o `"gradient_boosting"` |
| `SALIDA_DIR` | `""` | Carpeta opcional para exportar `resumen_pronostico.json`, `tabla_compras.csv` y `pronostico_semanal.csv` |
| `VENTANA_MA` | `4` | Ventana de media móvil pasada (semanas) |
| `Z_UMBRAL_QUIEBRE` | `2.0` | Umbral de z-score para apertura de quiebres |
| `PCT_UMBRAL_QUIEBRE` | `0.35` | Cambio porcentual mínimo para apertura de quiebres |
| `FACTOR_STOCK_SEGURIDAD` | `1.5` | Multiplicador de desviación estándar para stock de seguridad |
| `MIN_PCT_STOCK_SEGURIDAD` | `0.20` | Porcentaje mínimo del pronóstico usado como stock de seguridad |

## Pruebas automatizadas

```bash
PYTHONPATH=. pytest -v fase2/pronostico/test_pronostico.py
```
