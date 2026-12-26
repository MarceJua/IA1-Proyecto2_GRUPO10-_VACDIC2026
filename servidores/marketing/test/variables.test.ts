import { describe, expect, it } from "vitest";
import { calcularVariables } from "../src/variables.js";
import { datos, fixture } from "./apoyo.js";

describe("variables", () => {
  it("coinciden con variables() de abandono.py", () => {
    const calculadas = calcularVariables(datos, Date.parse(fixture.corte));
    expect(calculadas.size).toBe(Object.keys(fixture.esperado).length);
    for (const [id, fila] of Object.entries<Record<string, number>>(fixture.esperado)) {
      for (const [nombre, valor] of Object.entries(fila)) {
        expect(calculadas.get(Number(id))![nombre], `cliente ${id}, ${nombre}`).toBeCloseTo(valor, 6);
      }
    }
  });

  it("no usan ventas posteriores al corte", () => {
    const corte = Date.parse("2025-12-01T00:00:00Z");
    for (const f of calcularVariables(datos, corte).values()) expect(f.recencia_dias).toBeGreaterThan(0);
  });
});
