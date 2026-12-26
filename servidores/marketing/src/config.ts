// Configuración leída del entorno. Nada de IPs ni claves en el código.
import { fileURLToPath } from "node:url";

export interface Config {
  puerto: number;
  jwtSecret: Uint8Array;
  origenes: string[];
  bdUrl: string;
  modelsDir: string;
}

export function cargarConfig(env: NodeJS.ProcessEnv = process.env): Config {
  const secreto = env.JWT_SECRET?.trim();
  if (!secreto) throw new Error("La variable de entorno JWT_SECRET es obligatoria");
  const origenes =
    env.ALLOWED_ORIGINS ||
    "http://localhost,http://127.0.0.1,http://localhost:6274,http://127.0.0.1:6274";
  return {
    puerto: Number(env.PORT || 8003),
    jwtSecret: new TextEncoder().encode(secreto),
    origenes: origenes.split(",").map((o) => o.trim()),
    bdUrl: env.BD_MCP_URL || "http://localhost:8004/mcp",
    modelsDir: env.MODELS_DIR || fileURLToPath(new URL("../../../models", import.meta.url)),
  };
}
