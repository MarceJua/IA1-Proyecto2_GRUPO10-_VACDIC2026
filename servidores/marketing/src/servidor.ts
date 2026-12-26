// Capacidades MCP según el rol y servidor HTTP (Streamable HTTP en /mcp).
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { McpServer, ResourceTemplate } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { z } from "zod";
import { verificarToken, type Rol } from "./auth.js";
import type { Config } from "./config.js";
import type { Datos, Fuente } from "./datos.js";
import { explicar, probabilidades, versionAbandono, versionReglas, type Modelos } from "./modelos.js";
import { campana, centroidesOriginales, segmentar, type Segmentacion } from "./perfiles.js";
import { relacionados } from "./relacionados.js";
import { escalar, evaluarK, VARIABLES_DEFECTO } from "./segmentacion.js";
import { calcularVariables, corteActual, DEFINICIONES, DIA } from "./variables.js";

/** Estado compartido entre solicitudes: la última segmentación vive en memoria. */
export interface Contexto {
  modelos: Modelos;
  fuente: Fuente;
  segmentacion?: Segmentacion;
}

async function cargarVariables(fuente: Fuente) {
  const datos = await fuente.datos();
  if (!datos.ventas.length) throw new Error("La base no tiene ventas de clientes identificados");
  const corte = corteActual(datos);
  const fechaDatos = new Date(corte - DIA).toISOString().slice(0, 10);
  return { datos, vars: calcularVariables(datos, corte), fechaDatos };
}

function actual(ctx: Contexto): Segmentacion {
  if (!ctx.segmentacion) throw new Error("Aún no hay segmentación. Ejecute primero segmentar_clientes.");
  return ctx.segmentacion;
}

function perfilDe(s: Segmentacion, id: number) {
  const p = s.perfiles.find((x) => x.segmento_id === id);
  if (!p) throw new Error(`No existe el segmento ${id}. Disponibles: ${s.perfiles.map((x) => x.segmento_id).join(", ")}`);
  return p;
}

const nombreDe = (d: Datos, id: number) => d.clientes.find((c) => c.cliente_id === id)?.nombre;

export function crearServidor(ctx: Contexto, rol: Rol): McpServer {
  const s = new McpServer(
    { name: "robotin-marketing", version: "1.0.0" },
    { instructions: "Segmentación de clientes, riesgo de abandono y productos relacionados." },
  );
  const { modelos, fuente } = ctx;

  function tool(nombre: string, descripcion: string, entrada: z.ZodRawShape, correr: (a: any) => Promise<object>) {
    s.registerTool(nombre, { description: descripcion, inputSchema: entrada }, (async (args: any) => {
      try {
        const r = await correr(args);
        return { content: [{ type: "text" as const, text: JSON.stringify(r, null, 2) }] };
      } catch (e) {
        return { isError: true, content: [{ type: "text" as const, text: (e as Error).message }] };
      }
    }) as any);
  }

  tool("productos_relacionados",
    "Productos que se compran junto con el indicado, con soporte, confianza y lift (reglas de asociación).",
    { producto: z.string().min(1).max(100).describe("nombre del producto"), n: z.number().int().min(1).max(20).default(5) },
    ({ producto, n }) => relacionados(modelos, fuente, rol, producto, n));

  // Todo lo demás es analítica de clientes: solo gerente.
  if (rol !== "gerente") return s;

  const variablesZ = z.array(z.string()).min(1).optional()
    .describe(`variables a usar; por defecto: ${VARIABLES_DEFECTO.join(", ")}`);

  tool("evaluar_k",
    "Inercia (codo) y silueta para cada k, con el k sugerido y su justificación.",
    { k_min: z.number().int().min(2).default(2), k_max: z.number().int().min(2).max(20).default(10), variables: variablesZ },
    async ({ k_min, k_max, variables }) => {
      const { vars, fechaDatos } = await cargarVariables(fuente);
      const m = escalar(vars, variables ?? VARIABLES_DEFECTO);
      return { clientes: m.ids.length, variables: m.variables, fecha_datos: fechaDatos, ...evaluarK(m.z, k_min, k_max) };
    });

  tool("segmentar_clientes",
    "Ejecuta K-means con las variables escaladas. El k lo decide el usuario o evaluar_k.",
    { k: z.number().int().min(2).max(20), variables: variablesZ },
    async ({ k, variables }) => {
      const { datos, vars, fechaDatos } = await cargarVariables(fuente);
      const seg = segmentar(datos, vars, k, variables ?? VARIABLES_DEFECTO, fechaDatos);
      ctx.segmentacion = seg;
      return {
        segmentacion_id: seg.id, fecha_datos: fechaDatos, k, silueta: +seg.silueta.toFixed(4),
        variables: seg.matriz.variables,
        segmentos: seg.perfiles.map((p) => ({ segmento_id: p.segmento_id, nombre: p.nombre, tamano: p.tamano })),
        centroides: centroidesOriginales(seg),
      };
    });

  tool("describir_segmento", "Perfil de un segmento de la última segmentación.",
    { segmento_id: z.number().int().min(0) },
    async ({ segmento_id }) => ({ segmentacion_id: actual(ctx).id, ...perfilDe(actual(ctx), segmento_id) }));

  tool("segmento_de_cliente", "Segmento al que pertenece un cliente y distancia a su centroide.",
    { cliente_id: z.number().int().positive() },
    async ({ cliente_id }) => {
      const seg = actual(ctx);
      const c = seg.clientes.get(cliente_id);
      if (!c) throw new Error(`El cliente ${cliente_id} no tiene compras en la segmentación actual`);
      return {
        segmentacion_id: seg.id, cliente_id, segmento_id: c.segmento, nombre: perfilDe(seg, c.segmento).nombre,
        distancia_al_centroide: +c.distancia.toFixed(4),
      };
    });

  tool("riesgo_abandono", "Probabilidad de abandono de un cliente según el modelo de la Fase 2.",
    { cliente_id: z.number().int().positive() },
    async ({ cliente_id }) => {
      const { datos, vars, fechaDatos } = await cargarVariables(fuente);
      const fila = vars.get(cliente_id);
      if (!fila) throw new Error(`El cliente ${cliente_id} no existe o no tiene compras`);
      const [p] = await probabilidades(modelos, [fila]);
      const { umbral, horizonte_dias } = modelos.abandono.ficha;
      return {
        cliente_id, nombre: nombreDe(datos, cliente_id), probabilidad: +p.toFixed(4), umbral,
        en_riesgo: p >= umbral, horizonte_dias, fecha_datos: fechaDatos,
        variables_que_mas_pesan: await explicar(modelos, fila), modelo: versionAbandono(modelos),
      };
    });

  tool("clientes_en_riesgo", "Los n clientes con mayor probabilidad de abandono por encima del umbral.",
    { n: z.number().int().min(1).max(200).default(20), segmento_id: z.number().int().min(0).optional() },
    async ({ n, segmento_id }) => {
      const { datos, vars, fechaDatos } = await cargarVariables(fuente);
      const seg = segmento_id === undefined ? ctx.segmentacion : actual(ctx);
      if (segmento_id !== undefined) perfilDe(seg!, segmento_id);
      const ids = [...vars.keys()];
      const p = await probabilidades(modelos, ids.map((id) => vars.get(id)!));
      const { umbral } = modelos.abandono.ficha;
      const riesgo = ids.map((id, i) => ({ id, p: p[i] }))
        .filter((r) => r.p >= umbral && (segmento_id === undefined || seg!.clientes.get(r.id)?.segmento === segmento_id))
        .sort((a, b) => b.p - a.p);
      return {
        umbral, fecha_datos: fechaDatos, total_en_riesgo: riesgo.length,
        clientes: riesgo.slice(0, n).map((r) => ({
          cliente_id: r.id, nombre: nombreDe(datos, r.id), probabilidad: +r.p.toFixed(4),
          recencia_dias: Math.round(vars.get(r.id)!.recencia_dias),
          segmento_id: seg?.clientes.get(r.id)?.segmento ?? null,
        })),
        ...(seg ? {} : { nota: "Sin segmentación: ejecute segmentar_clientes para ver el segmento." }),
        modelo: versionAbandono(modelos),
      };
    });

  const proponer = async (segmento_id: number, objetivo?: string) => {
    const seg = actual(ctx);
    return { segmentacion_id: seg.id, ...campana(seg, perfilDe(seg, segmento_id), await fuente.datos(), objetivo) };
  };

  tool("proponer_campana", "Campaña concreta para un segmento, justificada con su perfil.",
    { segmento_id: z.number().int().min(0), objetivo: z.string().max(200).optional() },
    ({ segmento_id, objetivo }) => proponer(segmento_id, objetivo));

  // --- Resources ---------------------------------------------------------------
  const json = (uri: URL, datos: object) => ({
    contents: [{ uri: uri.href, mimeType: "application/json", text: JSON.stringify(datos, null, 2) }],
  });
  const recurso = (nombre: string, uri: string, descripcion: string, leer: () => object) =>
    s.registerResource(nombre, uri, { description: descripcion, mimeType: "application/json" },
      async (u) => json(u, leer()));

  recurso("variables", "marketing://variables", "Variables del clustering, cálculo y escalado.", () => ({
    definiciones: DEFINICIONES, variables_por_defecto: VARIABLES_DEFECTO,
    escalado: "Puntuación z: (valor - media) / desviación estándar.",
  }));
  recurso("segmentacion_actual", "marketing://segmentacion/actual", "Última segmentación.", () => {
    const seg = ctx.segmentacion;
    if (!seg) return { nota: "Aún no hay segmentación. Ejecute segmentar_clientes." };
    return {
      segmentacion_id: seg.id, fecha: seg.fecha, fecha_datos: seg.fecha_datos, k: seg.k,
      silueta: +seg.silueta.toFixed(4),
      segmentos: seg.perfiles.map((p) => ({ segmento_id: p.segmento_id, nombre: p.nombre, tamano: p.tamano })),
    };
  });
  s.registerResource("segmento",
    new ResourceTemplate("marketing://segmentos/{id}", {
      list: async () => ({
        resources: (ctx.segmentacion?.perfiles ?? []).map((p) => ({
          uri: `marketing://segmentos/${p.segmento_id}`, name: p.nombre,
        })),
      }),
    }),
    { description: "Perfil completo de un segmento y su campaña propuesta.", mimeType: "application/json" },
    async (uri, { id }) => json(uri, {
      perfil: perfilDe(actual(ctx), Number(id)), campana: await proponer(Number(id)),
    }));
  recurso("modelo_abandono", "marketing://modelos/abandono", "Ficha del modelo de abandono.", () => {
    const f = modelos.abandono.ficha;
    return {
      ...versionAbandono(modelos), horizonte_dias: f.horizonte_dias, umbral: f.umbral,
      metricas: f.metricas, linea_base: f.linea_base, matriz_confusion: f.metricas.matriz_confusion,
    };
  });
  recurso("reglas_asociacion", "marketing://reglas-asociacion", "Reglas principales y mínimos usados.", () => ({
    ...versionReglas(modelos), parametros: {
      min_soporte: modelos.reglas.parametros.min_soporte,
      min_confianza: modelos.reglas.parametros.min_confianza,
      min_lift: modelos.reglas.parametros.min_lift,
    },
    reglas: [...modelos.reglas.reglas].sort((a, b) => b.lift - a.lift).slice(0, 20).map((r) => ({
      si_compra: r.antecedentes, tambien: r.consecuentes, soporte: r.soporte, confianza: r.confianza, lift: r.lift,
    })),
  }));

  // --- Prompts -----------------------------------------------------------------
  const mensaje = (text: string) => ({ messages: [{ role: "user" as const, content: { type: "text" as const, text } }] });

  s.registerPrompt("plan_de_campanas",
    { description: "Arma el plan de campañas del mes.", argsSchema: { mes: z.string() } },
    ({ mes }) => mensaje(
      `Arma el plan de campañas de ${mes}.\n1. Llama a evaluar_k y explica qué k conviene.\n` +
      "2. Llama a segmentar_clientes con ese k.\n3. Para cada segmento llama a describir_segmento y proponer_campana.\n" +
      "4. Resume en una tabla: segmento, tamaño, objetivo, productos, canal, descuento, mensaje y métrica.\n" +
      "Usa solo datos devueltos por las herramientas."));
  s.registerPrompt("explicar_segmentacion",
    { description: "Explica la segmentación a un gerente, sin jerga." },
    () => mensaje(
      "Explícale a un gerente, sin tecnicismos, por qué se eligió ese número de grupos y qué distingue a cada uno.\n" +
      "Consulta evaluar_k y marketing://segmentacion/actual, y usa describir_segmento para cada grupo."));
  s.registerPrompt("plan_de_retencion",
    { description: "Campaña de retención para clientes en riesgo.", argsSchema: { segmento_id: z.string().optional() } },
    ({ segmento_id }) => mensaje(
      "Arma una campaña de retención.\n1. Llama a clientes_en_riesgo" +
      (segmento_id ? ` con segmento_id=${segmento_id}` : "") +
      ".\n2. Llama a describir_segmento de los segmentos con más clientes en riesgo.\n" +
      "3. Llama a proponer_campana con objetivo de retención.\n4. Presenta a quién contactar, con qué y cómo medirlo."));
  return s;
}

const rechazar = (res: ServerResponse, estado: number, error: string) => {
  res.writeHead(estado, { "Content-Type": "application/json" }).end(JSON.stringify({ error }));
};

/** Origin, token Bearer y un servidor MCP sin sesión por solicitud, según el rol del token. */
export function crearHttp(cfg: Config, ctx: Contexto) {
  return createServer(async (req: IncomingMessage, res: ServerResponse) => {
    try {
      const ruta = new URL(req.url ?? "/", "http://x").pathname;
      if (ruta === "/salud") return void res.end("ok");
      if (ruta !== "/mcp") return rechazar(res, 404, "no encontrado");
      const origen = req.headers.origin;
      if (origen && !cfg.origenes.includes(origen)) return rechazar(res, 403, "Origin no permitido");
      let rol: Rol;
      try {
        const token = /^Bearer (\S+)$/i.exec(req.headers.authorization ?? "")?.[1];
        rol = await verificarToken(token ?? "", cfg.jwtSecret);
      } catch {
        res.setHeader("WWW-Authenticate", "Bearer");
        return rechazar(res, 401, "token ausente o inválido");
      }
      // Sin sesiones no hay flujo SSE que abrir (GET) ni sesión que cerrar (DELETE).
      if (req.method !== "POST") {
        res.setHeader("Allow", "POST");
        return rechazar(res, 405, "método no permitido");
      }
      const servidor = crearServidor(ctx, rol);
      const transporte = new StreamableHTTPServerTransport({
        sessionIdGenerator: undefined, enableJsonResponse: true,
      });
      res.on("close", () => void servidor.close());
      await servidor.connect(transporte);
      await transporte.handleRequest(req, res);
    } catch (e) {
      console.error("error en la solicitud:", (e as Error).message);
      if (!res.headersSent) rechazar(res, 500, "error interno");
    }
  });
}
