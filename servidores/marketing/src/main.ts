// Servidor 3 · Marketing (MCP, Streamable HTTP en :8003/mcp).
import { cargarConfig } from "./config.js";
import { FuenteMCP } from "./datos.js";
import { cargarModelos } from "./modelos.js";
import { crearHttp } from "./servidor.js";

const cfg = cargarConfig();
const modelos = await cargarModelos(cfg.modelsDir);
const fuente = new FuenteMCP(cfg.bdUrl, cfg.jwtSecret);
crearHttp(cfg, { modelos, fuente }).listen(cfg.puerto, () =>
  console.log(`servidor marketing escuchando en :${cfg.puerto}/mcp`));
