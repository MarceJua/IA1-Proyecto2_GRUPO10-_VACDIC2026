// Fuente de datos en memoria a partir del fixture: las pruebas no necesitan la base.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Datos, Fuente } from "../src/datos.js";

export const fixture = JSON.parse(readFileSync(new URL("./fixtures/paridad.json", import.meta.url), "utf-8"));
export const MODELS = fileURLToPath(new URL("../../../models", import.meta.url));

export const datos: Datos = {
  ventas: fixture.ventas.map((v: any) => ({ ...v, fecha: Date.parse(v.fecha) })),
  detalles: fixture.detalles,
  productos: fixture.productos,
  clientes: fixture.clientes,
  sucursales: new Map(fixture.sucursales),
};

export const fuenteFalsa: Fuente = {
  datos: async () => datos,
  disponibilidad: async () => ({ productos: datos.productos, disponibles: new Set([1, 3, 4, 5, 6]) }),
};
