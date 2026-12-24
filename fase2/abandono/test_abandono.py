import json

import numpy as np
import onnxruntime as ort
import pandas as pd
import pytest

from fase2.abandono import abandono as ab


def datos_sinteticos(n_clientes=80, semilla=1):
    rng = np.random.default_rng(semilla)
    ventas, detalle = [], []
    for c in range(1, n_clientes + 1):
        fecha = pd.Timestamp("2025-01-01") + pd.Timedelta(days=int(rng.integers(0, 60)))
        fin = pd.Timestamp("2026-06-30")
        if c % 3 == 0:  # deja de comprar
            fin = fecha + pd.Timedelta(days=int(rng.integers(60, 420)))
        ritmo = int(rng.integers(8, 40))
        while fecha <= fin:
            v = len(ventas) + 1
            ventas.append((v, fecha, int(rng.integers(1, 3)), c, float(rng.uniform(20, 200))))
            detalle.append((v, int(rng.integers(1, 5)), 1, 30.0, float(rng.choice([0, 0, 10]))))
            fecha += pd.Timedelta(days=int(rng.integers(ritmo // 2, ritmo * 2)))
    return {
        "venta": pd.DataFrame(ventas, columns=["venta_id", "fecha", "sucursal_id",
                                               "cliente_id", "total"]),
        "detalle": pd.DataFrame(detalle, columns=["venta_id", "producto_id", "cantidad",
                                                  "precio_unitario", "descuento"]),
        "producto": pd.DataFrame({"producto_id": [1, 2, 3, 4], "categoria": list("abcd"),
                                  "costo": [10.0] * 4,
                                  "requiere_receta": [True, False, False, True]}),
        "cliente": pd.DataFrame({"cliente_id": range(1, n_clientes + 1),
                                 "nombre": [f"c{i}" for i in range(1, n_clientes + 1)],
                                 "afiliado_lealtad": [i % 2 == 0 for i in range(n_clientes)]}),
    }


def test_las_variables_no_miran_el_futuro():
    d = datos_sinteticos()
    lineas = ab.preparar_lineas(d)
    corte = pd.Timestamp("2025-09-01")
    todo = ab.variables(lineas, d["cliente"], corte, [1, 2])
    pasado = ab.variables(lineas[lineas["fecha"] < corte], d["cliente"], corte, [1, 2])
    pd.testing.assert_frame_equal(todo, pasado)


def test_la_etiqueta_solo_usa_el_horizonte():
    lineas = pd.DataFrame({"cliente_id": [1, 2], "fecha": pd.to_datetime(["2025-03-01",
                                                                          "2025-05-15"])})
    y = ab.etiqueta(lineas, pd.Index([1, 2]), pd.Timestamp("2025-02-01"), 60)
    assert y.tolist() == [0, 1]


def test_validacion_temporal():
    lineas = ab.preparar_lineas(datos_sinteticos())
    cfg = ab.Config()
    cortes, validacion, prueba = ab.elegir_cortes(lineas, cfg)
    h = pd.Timedelta(days=cfg.horizonte_dias)
    assert validacion == cortes[-1]
    assert all(c + h <= prueba for c in cortes)
    with pytest.raises(ValueError):
        ab.elegir_cortes(lineas, ab.Config(corte_prueba="2025-08-01",
                                           cortes_entrenamiento=["2025-05-01", "2025-07-15"]))


@pytest.mark.parametrize("modelo", ab.MODELOS)
def test_onnx_coincide_con_sklearn(tmp_path, modelo):
    r = ab.ejecutar(datos_sinteticos(), ab.Config(modelo=modelo, directorio_salida=str(tmp_path)))
    ficha = json.loads((tmp_path / "metrics.json").read_text(encoding="utf-8"))
    assert ficha["clasificador"] == modelo
    assert ficha["variables"] == list(r["x_prueba"].columns)

    sesion = ort.InferenceSession(str(tmp_path / ficha["archivo_modelo"]),
                                  providers=["CPUExecutionProvider"])
    x = r["x_prueba"].to_numpy(np.float32)
    p_onnx = sesion.run(None, {ficha["entrada"]: x})[1][:, 1]
    np.testing.assert_allclose(p_onnx, r["modelo"].predict_proba(x)[:, 1], atol=1e-4)
