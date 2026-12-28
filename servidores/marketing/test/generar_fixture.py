"""Genera fixtures/paridad.json con datos sintéticos y la función variables() real de abandono.py.

Uso (desde la raíz del repositorio):  python servidores/marketing/test/generar_fixture.py
"""
import json
import random
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from fase2.abandono.abandono import preparar_lineas, variables  # noqa: E402

r = random.Random(7)
CATEGORIAS = ["analgesico", "antigripal", "cronico", "vitaminas"]
productos = [{"producto_id": i, "nombre": f"P{i}", "presentacion": "caja", "categoria": CATEGORIAS[i % 4],
              "precio_venta": 10.0 + i, "costo": 5.0, "requiere_receta": i % 4 == 2} for i in range(1, 9)]
clientes = [{"cliente_id": i, "nombre": f"C{i}", "afiliado_lealtad": i % 2 == 0} for i in range(1, 31)]
inicio = pd.Timestamp("2025-06-01 09:00:00")
ventas, detalles = [], []
for v in range(1, 301):
    fecha = inicio + pd.Timedelta(days=r.randrange(0, 500), minutes=r.randrange(0, 600))
    ventas.append({"venta_id": v, "fecha": fecha, "sucursal_id": r.randint(1, 4),
                   "cliente_id": r.randint(1, 30), "total": round(r.uniform(10, 300), 2)})
    for _ in range(r.randint(1, 3)):
        detalles.append({"venta_id": v, "producto_id": r.randint(1, 8), "cantidad": r.randint(1, 3),
                         "precio_unitario": 10.0, "descuento": r.choice([0, 0, 0, 10])})

datos = {"venta": pd.DataFrame(ventas), "detalle": pd.DataFrame(detalles),
         "producto": pd.DataFrame(productos), "cliente": pd.DataFrame(clientes)}
corte = pd.Timestamp("2026-09-01")
esperado = variables(preparar_lineas(datos), datos["cliente"], corte, [1, 2, 3, 4])

salida = {
    "corte": "2026-09-01T00:00:00Z",
    "ventas": [{**v, "fecha": v["fecha"].isoformat() + "Z"} for v in ventas],
    "detalles": detalles,
    "productos": [{k: p[k] for k in p if k != "costo"} for p in productos],
    "clientes": clientes,
    "sucursales": [[i, f"S{i}"] for i in range(1, 5)],
    "esperado": {str(i): fila for i, fila in esperado.to_dict("index").items()},
}
ruta = Path(__file__).parent / "fixtures" / "paridad.json"
ruta.write_text(json.dumps(salida) + "\n", encoding="utf-8")
print(len(esperado), "clientes")
