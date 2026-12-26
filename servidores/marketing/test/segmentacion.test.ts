import { describe, expect, it } from "vitest";
import { agrupar, escalar, evaluarK, silueta, VARIABLES_DEFECTO } from "../src/segmentacion.js";
import { calcularVariables, corteActual } from "../src/variables.js";
import { datos } from "./apoyo.js";

// Tres nubes bien separadas: el k correcto es 3.
const nubes = [[0, 0], [10, 10], [-10, 10]].flatMap(([x, y]) =>
  Array.from({ length: 10 }, (_, i) => [x + (i % 3) * 0.1, y + (i % 4) * 0.1]));

describe("segmentación", () => {
  it("evaluar_k sugiere 3 con tres grupos claros", () => {
    const r = evaluarK(nubes, 2, 6);
    expect(r.k_sugerido).toBe(3);
    expect(r.k_codo).toBe(3);
    expect(r.tabla).toHaveLength(5);
  });

  it("la silueta de grupos separados es alta y el agrupamiento es repetible", () => {
    const g = agrupar(nubes, 3);
    expect(silueta(nubes, g.etiquetas, 3)).toBeGreaterThan(0.9);
    expect(agrupar(nubes, 3).etiquetas).toEqual(g.etiquetas);
  });

  it("escala a media 0 y rechaza variables desconocidas", () => {
    const vars = calcularVariables(datos, corteActual(datos));
    const m = escalar(vars, VARIABLES_DEFECTO);
    const media = m.z.reduce((s, f) => s + f[0], 0) / m.z.length;
    expect(media).toBeCloseTo(0, 6);
    expect(() => escalar(vars, ["inventada"])).toThrow(/desconocidas/);
  });
});
