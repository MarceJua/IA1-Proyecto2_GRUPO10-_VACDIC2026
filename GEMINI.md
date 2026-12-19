# Contexto y Contratos Globales — Proyecto 2: Robotín (Grupo 10)

## 1. Arquitectura y Puertos Fijos (Streamable HTTP `/mcp`)
Cada servidor corre en Docker en la computadora de su responsable, conectado vía Tailscale:
- **Servidor 1 · Medicina** (`servidores/medicina/`): Python + SWI-Prolog (`janus`) · Puerto `:8001/mcp` · Integrante 1
- **Servidor 2 · Soporte** (`servidores/soporte/`): Go + RAG (Ollama + `chromem-go`) · Puerto `:8002/mcp` · Integrante 1
- **Servidor 3 · Marketing** (`servidores/marketing/`): TypeScript + `ml-kmeans` + `onnxruntime-node` · Puerto `:8003/mcp` · Integrante 2
- **Servidor 4 · Base de Datos** (`servidores/base_datos/`): Go + `pgx` · Puerto `:8004/mcp` · Integrante 2
- **Servidor 5 · Citas** (`servidores/citas/`): Python + Google Calendar + `psycopg` · Puerto `:8005/mcp` · Integrante 3
- **Robotín Cliente** (`robotin/`): Python + LangChain/LangGraph + `langchain-mcp-adapters` + Streamlit/Gradio · Integrante 4

## 2. Contrato de Seguridad y JWT (HS256)
- Encabezado obligatorio: `Authorization: Bearer <token>`
- Payload estándar del JWT:
  ```json
  {
    "sub": "usuario_id",
    "rol": "cliente | farmaceutico | gerente",
    "cliente_id": 15,
    "sucursal_id": 1,
    "exp": 1735000000
  }```

- Todo servidor MCP debe rechazar con HTTP 401 cualquier solicitud sin token o con token inválido, y validar el encabezado Origin.
- El modelo de lenguaje NUNCA ve ni genera el token ni decide el cliente_id del rol cliente.
## 3. Reglas Críticas de Desarrollo
- Permisos en 3 capas: (1) roles.yaml en Robotín, (2) JWT en servidores MCP, (3) roles.sql (vistas + GRANT SELECT) y citas.sql (Row-Level Security + EXCLUDE USING gist).
- Cero hardcoding: No quemar IPs (usar servers.yaml), ni fechas de quiebres, ni k fijo de K-means, ni nombres de productos de práctica.
- Fase 2 (fase2/): Validación estrictamente temporal (nunca partición aleatoria). Exportar abandono a models/abandono/ (ONNX + metrics.json) y reglas a models/reglas/ (JSON + metrics.json).
- Seguridad de credenciales: Nunca subir .env, API keys ni credenciales de Google Calendar al repositorio.
