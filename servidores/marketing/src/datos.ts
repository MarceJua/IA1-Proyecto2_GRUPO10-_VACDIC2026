// Datos de la farmacia: SOLO por MCP al Servidor 4 (tool `consultar`) con token de rol gerente.
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { tokenServicio } from "./auth.js";

export interface Venta { venta_id: number; fecha: number; sucursal_id: number; cliente_id: number; total: number }
export interface Detalle { venta_id: number; producto_id: number; cantidad: number; descuento: number }
export interface Producto {
  producto_id: number; nombre: string; presentacion: string; categoria: string;
  precio_venta: number; requiere_receta: boolean;
}
export interface Cliente { cliente_id: number; nombre: string; afiliado_lealtad: boolean }
export interface Datos {
  ventas: Venta[];
  detalles: Detalle[];
  productos: Producto[];
  clientes: Cliente[];
  sucursales: Map<number, string>;
}
export interface Disponibilidad { productos: Producto[]; disponibles: Set<number> }

export interface Fuente {
  datos(): Promise<Datos>;
  disponibilidad(): Promise<Disponibilidad>;
}

type Fila = Record<string, any>;
const PAGINA = 500; // límite de filas del servidor de Base de datos

export class FuenteMCP implements Fuente {
  private cache?: { hasta: number; datos: Promise<Datos> };

  constructor(private url: string, private secreto: Uint8Array, private vigenciaMs = 60_000) {}

  private async conCliente<T>(uso: (consultar: (sql: string) => Promise<Fila[]>) => Promise<T>) {
    const cliente = new Client({ name: "robotin-marketing", version: "1.0.0" });
    const transporte = new StreamableHTTPClientTransport(new URL(this.url), {
      requestInit: { headers: { Authorization: `Bearer ${await tokenServicio(this.secreto)}` } },
    });
    try {
      await cliente.connect(transporte);
    } catch (e) {
      throw new Error(`No se pudo conectar con el servidor de Base de datos (${this.url}): ${(e as Error).message}`);
    }
    // El SELECT debe traer ORDER BY para que la paginación sea estable.
    const consultar = async (sql: string): Promise<Fila[]> => {
      const filas: Fila[] = [];
      for (let desde = 0; ; desde += PAGINA) {
        const r: any = await cliente.callTool({
          name: "consultar",
          arguments: { sql: `${sql} LIMIT ${PAGINA} OFFSET ${desde}`, limite: PAGINA },
        });
        if (r.isError) throw new Error(`Base de datos: ${r.content?.[0]?.text ?? "error"}`);
        const { columnas, filas: nuevas } = r.structuredContent;
        for (const f of nuevas) filas.push(Object.fromEntries(columnas.map((c: string, i: number) => [c, f[i]])));
        if (nuevas.length < PAGINA) return filas;
      }
    };
    try {
      return await uso(consultar);
    } finally {
      await cliente.close();
    }
  }

  datos(): Promise<Datos> {
    if (!this.cache || Date.now() > this.cache.hasta) {
      const datos = this.cargar();
      this.cache = { hasta: Date.now() + this.vigenciaMs, datos };
      datos.catch(() => (this.cache = undefined));
    }
    return this.cache.datos;
  }

  private cargar(): Promise<Datos> {
    return this.conCliente(async (q) => {
      const ventas = await q(
        "SELECT venta_id, fecha, sucursal_id, cliente_id, total FROM venta WHERE cliente_id IS NOT NULL ORDER BY venta_id");
      const detalles = await q(
        "SELECT venta_id, producto_id, cantidad, descuento FROM detalle_venta ORDER BY detalle_id");
      const productos = await q(SQL_PRODUCTOS);
      const clientes = await q("SELECT cliente_id, nombre, afiliado_lealtad FROM cliente ORDER BY cliente_id");
      const sucursales = await q("SELECT sucursal_id, nombre FROM sucursal ORDER BY sucursal_id");
      return {
        ventas: ventas.map((v) => ({
          venta_id: Number(v.venta_id), fecha: Date.parse(v.fecha), sucursal_id: Number(v.sucursal_id),
          cliente_id: Number(v.cliente_id), total: Number(v.total),
        })),
        detalles: detalles.map((d) => ({
          venta_id: Number(d.venta_id), producto_id: Number(d.producto_id),
          cantidad: Number(d.cantidad), descuento: Number(d.descuento),
        })),
        productos: productos.map(aProducto),
        clientes: clientes as Cliente[],
        sucursales: new Map(sucursales.map((s) => [Number(s.sucursal_id), String(s.nombre)])),
      };
    });
  }

  // Siempre en vivo: la disponibilidad para el cliente no puede salir de caché.
  disponibilidad(): Promise<Disponibilidad> {
    return this.conCliente(async (q) => {
      const productos = (await q(SQL_PRODUCTOS)).map(aProducto);
      const stock = await q(
        "SELECT producto_id FROM v_inventario_actual WHERE existencias > 0 ORDER BY producto_id, sucursal_id");
      return { productos, disponibles: new Set(stock.map((s) => Number(s.producto_id))) };
    });
  }
}

const SQL_PRODUCTOS =
  "SELECT producto_id, nombre, presentacion, categoria, precio_venta, requiere_receta FROM producto ORDER BY producto_id";

const aProducto = (p: Fila): Producto => ({
  producto_id: Number(p.producto_id), nombre: p.nombre, presentacion: p.presentacion,
  categoria: p.categoria, precio_venta: Number(p.precio_venta), requiere_receta: Boolean(p.requiere_receta),
});
