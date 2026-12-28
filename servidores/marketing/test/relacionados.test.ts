import { describe, expect, it } from "vitest";
import type { Modelos } from "../src/modelos.js";
import { relacionados } from "../src/relacionados.js";
import { fuenteFalsa } from "./apoyo.js";

// P1 -> P2 (con receta), P3 (disponible) y P7 (sin existencias).
const regla = (id: number, lift: number) => ({
  antecedentes: ["P1"], consecuentes: [`P${id}`], antecedentes_ids: [1], consecuentes_ids: [id],
  soporte: 0.05, confianza: 0.4, lift,
});
const modelos = {
  reglas: { version_formato: 1, fecha_generacion: "x", fecha_corte: "y", parametros: {}, aviso: "aviso",
    reglas: [regla(2, 3), regla(3, 2), regla(7, 1.5)] },
} as unknown as Modelos;

describe("productos_relacionados", () => {
  it("al cliente no le muestra receta ni agotados, ni sus indicadores", async () => {
    const r = await relacionados(modelos, fuenteFalsa, "cliente", "p1", 5);
    expect(r.relacionados.map((x) => x.producto_id)).toEqual([3]);
    expect(r.relacionados[0]).not.toHaveProperty("requiere_receta");
  });

  it("al farmacéutico le muestra todo, ordenado por lift y limitado a n", async () => {
    const r = await relacionados(modelos, fuenteFalsa, "farmaceutico", "P1", 2);
    expect(r.relacionados.map((x) => x.producto_id)).toEqual([2, 3]);
  });

  it("no inventa productos", async () => {
    await expect(relacionados(modelos, fuenteFalsa, "cliente", "inexistente", 5)).rejects.toThrow(/No existe/);
  });
});
