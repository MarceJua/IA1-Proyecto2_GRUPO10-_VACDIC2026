// K-means sobre variables escaladas (puntuación z). El k lo decide el usuario o evaluar_k.
import { kmeans } from "ml-kmeans";
import type { Variables } from "./variables.js";

export const VARIABLES_DEFECTO = [
  "recencia_dias", "frecuencia", "monto_total", "proporcion_receta",
  "proporcion_promocion", "concentracion_categoria", "proporcion_sucursal_habitual",
];

const SEMILLA = 42;
const INICIOS = 10;

export interface Matriz { ids: number[]; variables: string[]; z: number[][]; media: number[]; desviacion: number[] }

export function escalar(datos: Map<number, Variables>, variables: string[]): Matriz {
  const ids = [...datos.keys()];
  const disponibles = datos.get(ids[0]) ?? {};
  const malas = variables.filter((v) => !(v in disponibles));
  if (malas.length) throw new Error(`Variables desconocidas: ${malas.join(", ")}`);
  const columnas = variables.map((v) => ids.map((id) => datos.get(id)![v]));
  const media = columnas.map((c) => c.reduce((s, x) => s + x, 0) / c.length);
  const desviacion = columnas.map(
    (c, j) => Math.sqrt(c.reduce((s, x) => s + (x - media[j]) ** 2, 0) / c.length) || 1);
  const z = ids.map((_, i) => columnas.map((c, j) => (c[i] - media[j]) / desviacion[j]));
  return { ids, variables, z, media, desviacion };
}

export const distancia = (a: number[], b: number[]) => Math.sqrt(a.reduce((s, x, i) => s + (x - b[i]) ** 2, 0));

export interface Grupos { etiquetas: number[]; centroides: number[][]; inercia: number }

export function agrupar(z: number[][], k: number): Grupos {
  if (k < 2 || k >= z.length) throw new Error(`k debe estar entre 2 y ${z.length - 1}`);
  let mejor: Grupos | undefined;
  for (let i = 0; i < INICIOS; i++) {
    const r = kmeans(z, k, { seed: SEMILLA + i, initialization: "kmeans++" });
    const inercia = z.reduce((s, x, n) => s + distancia(x, r.centroids[r.clusters[n]]) ** 2, 0);
    if (!mejor || inercia < mejor.inercia) mejor = { etiquetas: r.clusters, centroides: r.centroids, inercia };
  }
  return mejor!;
}

export function silueta(z: number[][], etiquetas: number[], k: number): number {
  const tam = Array<number>(k).fill(0);
  for (const e of etiquetas) tam[e]++;
  let total = 0;
  for (let i = 0; i < z.length; i++) {
    const suma = Array<number>(k).fill(0);
    for (let j = 0; j < z.length; j++) if (i !== j) suma[etiquetas[j]] += distancia(z[i], z[j]);
    const propio = etiquetas[i];
    if (tam[propio] < 2) continue; // un grupo de un solo elemento aporta 0
    const a = suma[propio] / (tam[propio] - 1);
    let b = Infinity;
    for (let c = 0; c < k; c++) if (c !== propio && tam[c]) b = Math.min(b, suma[c] / tam[c]);
    if (Number.isFinite(b)) total += (b - a) / Math.max(a, b);
  }
  return total / z.length;
}

export interface Evaluacion { k: number; inercia: number; silueta: number }

/** Codo: el k cuyo punto queda más lejos de la recta que une el primero y el último. */
export function codo(tabla: Evaluacion[]): number {
  const [p, q] = [tabla[0], tabla[tabla.length - 1]];
  const dk = q.k - p.k || 1;
  const di = p.inercia - q.inercia || 1;
  const lejania = (e: Evaluacion) => 1 - (e.k - p.k) / dk - (e.inercia - q.inercia) / di;
  return tabla.reduce((m, e) => (lejania(e) > lejania(m) ? e : m)).k;
}

export function evaluarK(z: number[][], kMin: number, kMax: number) {
  const tope = Math.min(kMax, z.length - 1);
  if (kMin < 2 || kMin > tope) throw new Error(`Rango de k inválido: ${kMin}..${kMax}`);
  const tabla: Evaluacion[] = [];
  for (let k = kMin; k <= tope; k++) {
    const g = agrupar(z, k);
    tabla.push({ k, inercia: g.inercia, silueta: silueta(z, g.etiquetas, k) });
  }
  const mejor = tabla.reduce((m, e) => (e.silueta > m.silueta ? e : m));
  const quiebre = codo(tabla);
  const justificacion =
    `k=${mejor.k} tiene la silueta más alta (${mejor.silueta.toFixed(3)}), es decir, los grupos mejor separados. ` +
    (quiebre === mejor.k
      ? "El método del codo coincide."
      : `El método del codo apunta a k=${quiebre}: a partir de ahí la inercia baja más despacio. ` +
        "Elija según cuántas campañas distintas pueda atender.");
  return { tabla, k_sugerido: mejor.k, k_codo: quiebre, justificacion };
}
