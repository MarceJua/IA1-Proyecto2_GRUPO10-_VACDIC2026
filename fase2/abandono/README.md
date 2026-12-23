# Módulo 11 · Clasificador de abandono

## Ejecutar (desde la raíz del repositorio)

```bash
pip install -r fase2/abandono/requirements.txt
export DB_URL="postgresql+psycopg://robotin_gerente:<clave>@localhost:5433/farmacia"
mkdir -p fase2/salidas
python -m papermill fase2/notebooks/abandono.ipynb fase2/salidas/abandono.ipynb
python -m nbconvert --to html fase2/salidas/abandono.ipynb
```

En PowerShell: `$env:DB_URL = "..."`. Sin reporte: `python -m fase2.abandono.abandono`.

## Parámetros (variables de entorno)

| Variable | Por defecto | Qué es |
|---|---|---|
| `DB_URL` | obligatoria | Conexión a la base de la farmacia |
| `HORIZONTE_DIAS` | 60 | Días sin compra que definen abandono |
| `CORTES_ENTRENAMIENTO` | automáticos | Fechas separadas por coma |
| `CORTE_PRUEBA` | el más reciente con etiqueta | Fecha |
| `PASO_CORTES_DIAS` | 30 | Separación entre cortes automáticos |
| `HISTORIA_MINIMA_DIAS` | 90 | Historia antes del primer corte |
| `MODELO` | auto | `logistica`, `arbol`, `bosque`, `gradient_boosting` |
| `UMBRAL` | menor costo en validación | Umbral de decisión |
| `COSTO_CAMPANA` | 15 | Q por cliente contactado (supuesto) |
| `TASA_RETENCION` | 0.30 | Abandonos que la campaña evita (supuesto) |
| `DIAS_LINEA_BASE` | 45 | Regla de la línea base |
| `DIRECTORIO_SALIDA` | models/abandono | Destino del modelo |

## Contrato del modelo para Marketing

- `modelo_abandono.onnx`: entrada `variables` (float32, `[n, len(variables)]`), en el orden de
  `metrics.json > variables`. La segunda salida son las probabilidades `[n, 2]`; la columna 1 es
  abandono. El segmento K-means se calcula dentro del modelo.
- `metrics.json`: `clasificador`, `umbral`, `fecha_corte`, `horizonte_dias`, `variables`,
  `referencia` (mediana de quien sí vuelve), `metricas`, `linea_base`, `comparacion`,
  `importancia` y `parametros`.
- El cálculo de cada variable está en la función `variables()` de `abandono.py`. Las columnas
  `sucursal_habitual_<id>` dependen de las sucursales de la base usada para entrenar.
