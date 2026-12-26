// Artefactos de la Fase 2: se cargan al iniciar y nunca se reentrenan dentro de una tool.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import * as ort from "onnxruntime-node";
import type { Variables } from "./variables.js";

export interface Regla {
  antecedentes: string[];
  consecuentes: string[];
  antecedentes_ids: number[];
  consecuentes_ids: number[];
  soporte: number;
  confianza: number;
  lift: number;
}

export interface Modelos {
  abandono: { ficha: any; sesion: ort.InferenceSession };
  reglas: { version_formato: number; fecha_generacion: string; fecha_corte: string;
    parametros: any; aviso: string; reglas: Regla[] };
}

const leerJson = (ruta: string) => JSON.parse(readFileSync(ruta, "utf-8"));

export async function cargarModelos(dir: string): Promise<Modelos> {
  // onnxruntime envía telemetría por defecto; este servidor maneja datos de clientes.
  process.env.ORT_DISABLE_TELEMETRY ??= "1";
  const ficha = leerJson(join(dir, "abandono", "metrics.json"));
  const sesion = await ort.InferenceSession.create(join(dir, "abandono", ficha.archivo_modelo));
  return { abandono: { ficha, sesion }, reglas: leerJson(join(dir, "reglas", "reglas.json")) };
}

export async function probabilidades(m: Modelos, filas: Variables[]): Promise<number[]> {
  const { ficha, sesion } = m.abandono;
  const nombres: string[] = ficha.variables;
  const faltan = nombres.filter((n) => !(n in filas[0]) && !n.startsWith("sucursal_habitual_"));
  if (faltan.length) throw new Error(`El modelo pide variables que Marketing no calcula: ${faltan.join(", ")}`);
  const x = new Float32Array(filas.length * nombres.length);
  filas.forEach((f, i) => nombres.forEach((n, j) => (x[i * nombres.length + j] = f[n] ?? 0)));
  const salida = await sesion.run({
    [sesion.inputNames[0]]: new ort.Tensor("float32", x, [filas.length, nombres.length]),
  });
  const p = salida[sesion.outputNames[1]].data as Float32Array; // [n, 2]; columna 1 = abandono
  return filas.map((_, i) => p[i * 2 + 1]);
}

/** Cuánto baja el riesgo si cada variable fuera la de un cliente que sí vuelve. */
export async function explicar(m: Modelos, fila: Variables, n = 3) {
  const { variables, referencia } = m.abandono.ficha;
  const casos = [fila, ...variables.map((v: string) => ({ ...fila, [v]: referencia[v] }))];
  const p = await probabilidades(m, casos);
  return (variables as string[])
    .map((v, i) => ({ variable: v, valor: +(fila[v] ?? 0).toFixed(2),
      tipico_de_quien_vuelve: +referencia[v].toFixed(2), aporte: +(p[0] - p[i + 1]).toFixed(4) }))
    .filter((r) => r.aporte > 0)
    .sort((a, b) => b.aporte - a.aporte)
    .slice(0, n);
}

export const versionAbandono = (m: Modelos) => {
  const f = m.abandono.ficha;
  return { modelo: "abandono", version_formato: f.version_formato, clasificador: f.clasificador, fecha_corte: f.fecha_corte };
};

export const versionReglas = (m: Modelos) => {
  const r = m.reglas;
  return { modelo: "reglas", version_formato: r.version_formato, fecha_generacion: r.fecha_generacion, fecha_corte: r.fecha_corte };
};
