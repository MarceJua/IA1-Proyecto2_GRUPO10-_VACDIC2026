import type { AddressInfo } from "node:net";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { SignJWT } from "jose";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { cargarConfig } from "../src/config.js";
import { cargarModelos } from "../src/modelos.js";
import { crearHttp, type Contexto } from "../src/servidor.js";
import { datos, fuenteFalsa, MODELS } from "./apoyo.js";

const SECRETO = "secreto-solo-para-pruebas-0123456789abcdef";
const cfg = cargarConfig({ JWT_SECRET: SECRETO, MODELS_DIR: MODELS });
let http: ReturnType<typeof crearHttp>;
let url: string;
let ctx: Contexto;

const token = (rol: string, clave = SECRETO, vence = "5m") =>
  new SignJWT({ rol }).setProtectedHeader({ alg: "HS256" }).setSubject("prueba")
    .setExpirationTime(vence).sign(new TextEncoder().encode(clave));

async function cliente(rol: string) {
  const c = new Client({ name: "prueba", version: "1" });
  await c.connect(new StreamableHTTPClientTransport(new URL(url), {
    requestInit: { headers: { Authorization: `Bearer ${await token(rol)}` } },
  }));
  return c;
}

async function llamar(c: Client, name: string, args: object = {}) {
  const r: any = await c.callTool({ name, arguments: args as Record<string, unknown> });
  return { error: Boolean(r.isError), texto: r.content[0].text, datos: r.isError ? null : JSON.parse(r.content[0].text) };
}

beforeAll(async () => {
  ctx = { modelos: await cargarModelos(cfg.modelsDir), fuente: fuenteFalsa };
  http = crearHttp(cfg, ctx);
  await new Promise<void>((ok) => http.listen(0, ok));
  url = `http://127.0.0.1:${(http.address() as AddressInfo).port}/mcp`;
});
afterAll(() => void http.close());

describe("seguridad", () => {
  const pedir = (headers: Record<string, string>) =>
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: "{}" });

  it("401 sin token, con firma falsa, vencido o rol desconocido", async () => {
    expect((await pedir({})).status).toBe(401);
    for (const t of [await token("gerente", "otra-clave-0123456789abcdef0123456789"),
      await token("gerente", SECRETO, "-1m"), await token("admin")]) {
      expect((await pedir({ Authorization: `Bearer ${t}` })).status).toBe(401);
    }
  });

  it("403 con Origin no permitido", async () => {
    expect((await pedir({ Origin: "http://malo.example" })).status).toBe(403);
  });

  it.each(["cliente", "farmaceutico"])("%s solo ve productos_relacionados", async (rol) => {
    const c = await cliente(rol);
    expect((await c.listTools()).tools.map((t) => t.name)).toEqual(["productos_relacionados"]);
    expect((await llamar(c, "clientes_en_riesgo")).error).toBe(true);
    await c.close();
  });
});

describe("gerente", () => {
  it("tiene 8 tools, 5 resources y 3 prompts", async () => {
    const c = await cliente("gerente");
    expect((await c.listTools()).tools).toHaveLength(8);
    const fijos = (await c.listResources()).resources.filter((r) => !r.uri.startsWith("marketing://segmentos/"));
    const plantillas = (await c.listResourceTemplates()).resourceTemplates;
    expect(fijos.length + plantillas.length).toBe(5);
    expect((await c.listPrompts()).prompts).toHaveLength(3);
    await c.close();
  });

  it("segmenta, describe y propone campaña sin productos con receta", async () => {
    ctx.segmentacion = undefined;
    const c = await cliente("gerente");
    expect((await llamar(c, "describir_segmento", { segmento_id: 0 })).texto).toMatch(/segmentar_clientes/);
    const k = await llamar(c, "evaluar_k", { k_max: 5 });
    expect(k.datos.tabla).toHaveLength(4);
    const s = await llamar(c, "segmentar_clientes", { k: 3 });
    expect(s.datos.segmentos.reduce((n: number, x: any) => n + x.tamano, 0)).toBe(30);
    expect((await llamar(c, "segmento_de_cliente", { cliente_id: 1 })).datos.segmento_id).toBeLessThan(3);
    const camp = await llamar(c, "proponer_campana", { segmento_id: 0 });
    const conReceta = datos.productos.filter((p) => p.requiere_receta).map((p) => `${p.nombre} (${p.presentacion})`);
    expect(camp.datos.productos.filter((p: string) => conReceta.includes(p))).toEqual([]);
    const r: any = await c.readResource({ uri: "marketing://segmentos/0" });
    expect(JSON.parse(r.contents[0].text).campana.segmento_id).toBe(0);
    await c.close();
  });

  it("puntúa abandono con el ONNX del equipo", async () => {
    const c = await cliente("gerente");
    const lista = await llamar(c, "clientes_en_riesgo", { n: 5 });
    expect(lista.error).toBe(false);
    expect(lista.datos.clientes.every((x: any) => x.probabilidad >= lista.datos.umbral)).toBe(true);
    const uno = await llamar(c, "riesgo_abandono", { cliente_id: 1 });
    expect(uno.datos.probabilidad).toBeGreaterThanOrEqual(0);
    expect(uno.datos.probabilidad).toBeLessThanOrEqual(1);
    expect(uno.datos.modelo.fecha_corte).toBeTruthy();
    await c.close();
  });
});
