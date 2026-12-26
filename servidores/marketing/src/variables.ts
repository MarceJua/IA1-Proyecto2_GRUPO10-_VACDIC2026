// Variables por cliente. Deben coincidir con `variables()` de fase2/abandono/abandono.py,
// porque el modelo ONNX fue entrenado con ellas.
import type { Datos } from "./datos.js";

export const DIA = 86_400_000;
export type Variables = Record<string, number>;

/** Fecha de corte para puntuar hoy: el día siguiente a la última venta. */
export function corteActual(d: Datos): number {
  let ultima = 0;
  for (const v of d.ventas) if (v.fecha > ultima) ultima = v.fecha;
  return Math.floor(ultima / DIA) * DIA + DIA;
}

export function calcularVariables(d: Datos, corte: number): Map<number, Variables> {
  const productos = new Map(d.productos.map((p) => [p.producto_id, p]));
  const lineasPorVenta = new Map<number, Datos["detalles"]>();
  for (const l of d.detalles) {
    if (!productos.has(l.producto_id)) continue;
    const lista = lineasPorVenta.get(l.venta_id);
    if (lista) lista.push(l);
    else lineasPorVenta.set(l.venta_id, [l]);
  }
  const porCliente = new Map<number, Datos["ventas"]>();
  for (const v of d.ventas) {
    if (v.fecha >= corte || !lineasPorVenta.has(v.venta_id)) continue;
    const lista = porCliente.get(v.cliente_id);
    if (lista) lista.push(v);
    else porCliente.set(v.cliente_id, [v]);
  }

  const afiliados = new Map(d.clientes.map((c) => [c.cliente_id, c.afiliado_lealtad]));
  const sucursales = [...d.sucursales.keys()].sort((a, b) => a - b);
  const categorias = [...new Set(d.productos.map((p) => p.categoria))].sort();
  const salida = new Map<number, Variables>();

  for (const id of [...porCliente.keys()].sort((a, b) => a - b)) {
    const ventas = porCliente.get(id)!;
    const fechas = ventas.map((v) => v.fecha);
    const recencia = (corte - Math.max(...fechas)) / DIA;
    const antiguedad = (corte - Math.min(...fechas)) / DIA;
    const frecuencia = ventas.length;
    const monto = ventas.reduce((s, v) => s + v.total, 0);
    const desde = (dias: number) => ventas.filter((v) => v.fecha >= corte - dias * DIA);
    const ult90 = desde(90);
    const ult45 = desde(45).length;
    const intervalo = (antiguedad - recencia) / Math.max(frecuencia - 1, 1);

    const lineas = ventas.flatMap((v) => lineasPorVenta.get(v.venta_id)!);
    const porCategoria = new Map<string, number>();
    let receta = 0;
    let promo = 0;
    for (const l of lineas) {
      const p = productos.get(l.producto_id)!;
      porCategoria.set(p.categoria, (porCategoria.get(p.categoria) ?? 0) + 1);
      if (p.requiere_receta) receta++;
      if (l.descuento > 0) promo++;
    }
    const porSucursal = new Map<number, number>();
    for (const v of ventas) porSucursal.set(v.sucursal_id, (porSucursal.get(v.sucursal_id) ?? 0) + 1);
    const maximo = Math.max(...porSucursal.values());
    // Empate: la sucursal de menor id, igual que idxmax en pandas.
    const principal = sucursales.find((s) => porSucursal.get(s) === maximo);

    const f: Variables = {
      recencia_dias: recencia,
      antiguedad_dias: antiguedad,
      frecuencia,
      monto_total: monto,
      ticket_promedio: monto / frecuencia,
      compras_90d: ult90.length,
      monto_90d: ult90.reduce((s, v) => s + v.total, 0),
      tendencia_90d: ult45 - (ult90.length - ult45),
      intervalo_medio_dias: intervalo,
      recencia_sobre_intervalo: recencia / Math.max(intervalo, 1),
      num_categorias: porCategoria.size,
      concentracion_categoria: Math.max(...porCategoria.values()) / lineas.length,
      proporcion_receta: receta / lineas.length,
      proporcion_promocion: promo / lineas.length,
      proporcion_sucursal_habitual: maximo / frecuencia,
      afiliado_lealtad: afiliados.get(id) ? 1 : 0,
    };
    for (const s of sucursales) f[`sucursal_habitual_${s}`] = principal === s ? 1 : 0;
    for (const c of categorias) f[`categoria_${c}`] = (porCategoria.get(c) ?? 0) / lineas.length;
    salida.set(id, f);
  }
  return salida;
}

export const DEFINICIONES: Record<string, string> = {
  recencia_dias: "Días desde la última compra hasta la fecha de corte.",
  antiguedad_dias: "Días desde la primera compra.",
  frecuencia: "Número de compras.",
  monto_total: "Suma en quetzales de todas las compras.",
  ticket_promedio: "Monto total entre número de compras.",
  compras_90d: "Compras en los últimos 90 días.",
  monto_90d: "Monto de los últimos 90 días.",
  tendencia_90d: "Compras de los últimos 45 días menos las de los 45 anteriores.",
  intervalo_medio_dias: "Promedio de días entre compras.",
  recencia_sobre_intervalo: "Recencia dividida entre el intervalo medio (mayor que 1: se está atrasando).",
  num_categorias: "Categorías distintas compradas.",
  concentracion_categoria: "Fracción de líneas en la categoría principal.",
  proporcion_receta: "Fracción de líneas de productos con receta.",
  proporcion_promocion: "Fracción de líneas compradas con descuento.",
  proporcion_sucursal_habitual: "Fracción de compras en la sucursal más usada.",
  afiliado_lealtad: "1 si está afiliado al programa de lealtad.",
  "sucursal_habitual_<id>": "1 si esa es su sucursal más usada.",
  "categoria_<nombre>": "Fracción de líneas del cliente en esa categoría (categorías preferidas).",
};
