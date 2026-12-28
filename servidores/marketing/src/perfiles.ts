// Segmentación guardada, perfiles, nombres y campañas. Nunca se promocionan productos con receta.
import { randomUUID } from "node:crypto";
import type { Datos } from "./datos.js";
import { agrupar, distancia, escalar, silueta, type Matriz } from "./segmentacion.js";
import type { Variables } from "./variables.js";

const PERFIL = [
  "recencia_dias", "frecuencia", "monto_total", "ticket_promedio",
  "proporcion_receta", "proporcion_promocion",
] as const;

export interface Perfil {
  segmento_id: number;
  nombre: string;
  tamano: number;
  promedios: Variables;
  categorias_principales: { categoria: string; proporcion: number }[];
  sucursales_principales: { sucursal: string; clientes: number }[];
}

export interface Segmentacion {
  id: string;
  fecha: string;
  fecha_datos: string;
  k: number;
  silueta: number;
  matriz: Matriz;
  centroides: number[][];
  clientes: Map<number, { segmento: number; distancia: number }>;
  general: Variables;
  perfiles: Perfil[];
  variables_clientes: Map<number, Variables>;
}

const promedio = (filas: Variables[], v: string) => filas.reduce((s, f) => s + f[v], 0) / filas.length;

export function nombrar(p: Variables, g: Variables): string {
  if (p.recencia_dias > g.recencia_dias * 1.8) return "Clientes que se están alejando";
  if (p.proporcion_receta > g.proporcion_receta * 1.15 && p.frecuencia >= g.frecuencia) return "Crónicos fieles";
  if (p.monto_total > g.monto_total * 1.25) return "Compradores de alto valor";
  if (p.proporcion_promocion > g.proporcion_promocion * 1.25) return "Cazadores de ofertas";
  if (p.frecuencia < g.frecuencia * 0.6) return "Compradores ocasionales";
  if (p.proporcion_receta > g.proporcion_receta * 1.15) return "Compradores con receta";
  return "Clientes regulares";
}

export function segmentar(
  datos: Datos, vars: Map<number, Variables>, k: number, variables: string[], fechaDatos: string,
): Segmentacion {
  const matriz = escalar(vars, variables);
  const g = agrupar(matriz.z, k);
  const general: Variables = Object.fromEntries(PERFIL.map((v) => [v, promedio([...vars.values()], v)]));
  const clientes = new Map(matriz.ids.map((id, i) => [id, {
    segmento: g.etiquetas[i], distancia: distancia(matriz.z[i], g.centroides[g.etiquetas[i]]),
  }]));

  const perfiles: Perfil[] = [];
  const usados = new Map<string, number>();
  for (let s = 0; s < k; s++) {
    const filas = matriz.ids.filter((_, i) => g.etiquetas[i] === s).map((id) => vars.get(id)!);
    if (!filas.length) continue;
    const promedios: Variables = Object.fromEntries(PERFIL.map((v) => [v, promedio(filas, v)]));
    const categorias = Object.keys(filas[0]).filter((c) => c.startsWith("categoria_"))
      .map((c) => ({ categoria: c.slice("categoria_".length), proporcion: promedio(filas, c) }))
      .sort((a, b) => b.proporcion - a.proporcion).slice(0, 3);
    const sucursales = [...datos.sucursales]
      .map(([id, sucursal]) => ({
        sucursal, clientes: filas.filter((f) => f[`sucursal_habitual_${id}`] === 1).length,
      }))
      .sort((a, b) => b.clientes - a.clientes).slice(0, 2);
    const base = nombrar(promedios, general);
    const veces = (usados.get(base) ?? 0) + 1;
    usados.set(base, veces);
    const nombre = veces === 1 ? base : `${base} (grupo ${veces})`;
    perfiles.push({ segmento_id: s, nombre, tamano: filas.length, promedios,
      categorias_principales: categorias, sucursales_principales: sucursales });
  }

  return {
    id: randomUUID().slice(0, 8), fecha: new Date().toISOString(), fecha_datos: fechaDatos,
    k, silueta: silueta(matriz.z, g.etiquetas, k), matriz, centroides: g.centroides,
    clientes, general, perfiles, variables_clientes: vars,
  };
}

export const centroidesOriginales = (s: Segmentacion) =>
  s.centroides.map((c, segmento_id) => ({
    segmento_id,
    valores: Object.fromEntries(s.matriz.variables.map(
      (v, j) => [v, +(c[j] * s.matriz.desviacion[j] + s.matriz.media[j]).toFixed(3)])),
  }));

export function campana(s: Segmentacion, perfil: Perfil, datos: Datos, objetivo?: string) {
  const miembros = new Set([...s.clientes].filter(([, c]) => c.segmento === perfil.segmento_id).map(([id]) => id));
  const ventas = new Set(datos.ventas.filter((v) => miembros.has(v.cliente_id)).map((v) => v.venta_id));
  const unidades = new Map<number, number>();
  for (const d of datos.detalles) {
    if (ventas.has(d.venta_id)) unidades.set(d.producto_id, (unidades.get(d.producto_id) ?? 0) + d.cantidad);
  }
  const productos = datos.productos
    .filter((p) => !p.requiere_receta && unidades.has(p.producto_id))
    .sort((a, b) => unidades.get(b.producto_id)! - unidades.get(a.producto_id)!)
    .slice(0, 3)
    .map((p) => `${p.nombre} (${p.presentacion})`);

  const tipo = perfil.nombre.replace(/ \(grupo \d+\)$/, "");
  const planes: Record<string, [string, string, number, string, string]> = {
    "Clientes que se están alejando": ["Recuperar a quienes dejaron de comprar", "Mensaje de texto y correo", 15,
      "Te extrañamos: vuelve y aprovecha tu descuento de regreso.", "Porcentaje que vuelve a comprar en 30 días"],
    "Crónicos fieles": ["Mantener la continuidad de compra", "Recordatorio por mensaje y entrega a domicilio", 5,
      "Te recordamos tu reposición; podemos llevarla a tu casa.", "Clientes que reponen dentro de su intervalo habitual"],
    "Compradores de alto valor": ["Fidelizar a quienes más aportan", "Contacto personal desde la sucursal", 10,
      "Gracias por preferirnos: este beneficio es exclusivo para ti.", "Retención y monto promedio a 60 días"],
    "Cazadores de ofertas": ["Subir el tamaño de la compra", "Cupón por correo", 12,
      "Cupón por tiempo limitado al llevar dos productos.", "Uso del cupón y ticket promedio"],
    "Compradores ocasionales": ["Aumentar la frecuencia de visita", "Redes sociales y correo", 10,
      "Tu próxima visita tiene descuento.", "Compras por cliente en 90 días"],
  };
  const [meta, canal, descuento, mensaje, metrica] = planes[tipo] ?? [
    "Ampliar la compra habitual", "Correo y aviso en mostrador", 8,
    "Complementa tu compra con un descuento.", "Categorías por cliente y ticket promedio"];
  const p = perfil.promedios;
  return {
    segmento_id: perfil.segmento_id,
    segmento: perfil.nombre,
    objetivo: objetivo || meta,
    productos,
    canal,
    descuento_pct: descuento,
    mensaje,
    metrica_de_exito: metrica,
    justificacion:
      `${perfil.tamano} clientes; recencia media ${p.recencia_dias.toFixed(0)} días (general ` +
      `${s.general.recencia_dias.toFixed(0)}), ${p.frecuencia.toFixed(1)} compras (general ` +
      `${s.general.frecuencia.toFixed(1)}), Q${p.monto_total.toFixed(2)} acumulados (general ` +
      `Q${s.general.monto_total.toFixed(2)}); ${(p.proporcion_promocion * 100).toFixed(1)}% de líneas en promoción y ` +
      `${(p.proporcion_receta * 100).toFixed(1)}% con receta.`,
    restriccion: "No se promocionan productos que requieren receta.",
  };
}
