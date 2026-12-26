# Servidor 3 · Marketing (TypeScript, `:8003/mcp`)

Segmentación K-means, riesgo de abandono (ONNX) y productos relacionados (reglas JSON).
Los datos de la farmacia se leen **solo** por MCP al Servidor 4 con un token de servicio de rol gerente.

## Ejecutar

```bash
# Primero el Servidor 4 (servidores/base_datos). Luego, en esta carpeta:
JWT_SECRET=<secreto> docker compose up -d --build

# Sin Docker (Node 22):
npm ci && npm run build
JWT_SECRET=<secreto> npm start
```

| Variable | Por defecto | Qué es |
|---|---|---|
| `JWT_SECRET` | obligatoria | Secreto HS256 compartido del grupo |
| `PORT` | 8003 | Puerto |
| `BD_MCP_URL` | `http://localhost:8004/mcp` | Servidor de Base de datos |
| `MODELS_DIR` | `../../models` | Artefactos de la Fase 2, cargados al iniciar |
| `ALLOWED_ORIGINS` | localhost y MCP Inspector | Valores de `Origin` permitidos |

Tras reentrenar los modelos hay que reiniciar el servidor: `docker compose restart`.

## Capacidades

| Tipo | Nombre | Roles |
|---|---|---|
| Tool | `productos_relacionados` | cliente, farmacéutico, gerente |
| Tool | `evaluar_k`, `segmentar_clientes`, `describir_segmento`, `segmento_de_cliente` | gerente |
| Tool | `riesgo_abandono`, `clientes_en_riesgo`, `proponer_campana` | gerente |
| Resource | `marketing://variables`, `marketing://segmentacion/actual`, `marketing://segmentos/{id}` | gerente |
| Resource | `marketing://modelos/abandono`, `marketing://reglas-asociacion` | gerente |
| Prompt | `plan_de_campanas`, `explicar_segmentacion`, `plan_de_retencion` | gerente |

- Al cliente no se le muestran productos con receta ni sin existencias. Ninguna campaña promociona productos con receta.
- El `k` lo decide el usuario o `evaluar_k`. La última segmentación vive en memoria: al reiniciar hay que repetirla.

## Pruebas

```bash
npm test
python servidores/marketing/test/generar_fixture.py   # desde la raíz, si cambia variables()
```

Si las pruebas fallan con `Invalid character in chunk size`, un antivirus está reescribiendo
las respuestas HTTP locales: ejecútelas en un contenedor o excluya `localhost` del escudo web.
