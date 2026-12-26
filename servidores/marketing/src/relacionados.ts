// productos_relacionados: reglas de asociación + disponibilidad y receta vigentes en la base.
import type { Rol } from "./auth.js";
import type { Fuente, Producto } from "./datos.js";
import { versionReglas, type Modelos } from "./modelos.js";

export const normalizar = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();

export async function relacionados(m: Modelos, fuente: Fuente, rol: Rol, producto: string, n: number) {
  const { productos, disponibles } = await fuente.disponibilidad();
  const buscado = normalizar(producto);
  let hallados = productos.filter((p) => normalizar(p.nombre) === buscado);
  if (!hallados.length && buscado.length >= 3) {
    hallados = productos.filter((p) => normalizar(p.nombre).includes(buscado));
  }
  if (!hallados.length) throw new Error(`No existe en el catálogo un producto llamado "${producto}"`);

  const ids = new Set(hallados.map((p) => p.producto_id));
  const porId = new Map<number, Producto>(productos.map((p) => [p.producto_id, p]));
  const mejores = new Map<number, any>();
  for (const r of m.reglas.reglas) {
    if (!r.antecedentes_ids.some((id) => ids.has(id))) continue;
    for (const id of r.consecuentes_ids) {
      const p = porId.get(id);
      if (!p || ids.has(id)) continue;
      const disponible = disponibles.has(id);
      if (rol === "cliente" && (p.requiere_receta || !disponible)) continue;
      if ((mejores.get(id)?.lift ?? 0) >= r.lift) continue;
      mejores.set(id, {
        producto_id: id, nombre: p.nombre, presentacion: p.presentacion, precio_venta: p.precio_venta,
        ...(rol === "cliente" ? {} : { requiere_receta: p.requiere_receta, disponible }),
        junto_con: r.antecedentes, soporte: r.soporte, confianza: r.confianza, lift: r.lift,
      });
    }
  }
  const lista = [...mejores.values()].sort((a, b) => b.lift - a.lift).slice(0, n);
  return {
    producto: hallados.map((p) => `${p.nombre} (${p.presentacion})`),
    relacionados: lista,
    ...(lista.length ? {} : { nota: "No hay reglas de asociación con productos que se puedan mostrar." }),
    aviso: m.reglas.aviso,
    modelo: versionReglas(m),
  };
}
