# Servidor 1 MCP · Tarjeta de Medicina (Python + SWI-Prolog `janus`)

- **Responsable:** Integrante 1 · Conocimiento (`int1-conocimiento`)
- **Puerto fijo:** `:8001/mcp` (Streamable HTTP)
- **Roles autorizados:** `farmaceutico`, `gerente` (rechaza sin token / token inválido con HTTP `401` y rol `cliente` con HTTP `403`).
- **Base de conocimiento:** `conocimiento.pl` (toda la lógica de diagnóstico, signos de alarma, contraindicaciones, alergias, interacciones y alternativas terapéuticas vive en SWI-Prolog, consultado vía `janus_swi`).
- **Existencias:** Se consultan por MCP al Servidor 4 · Base de Datos (`:8004/mcp`) mediante un token JWT de servicio con rol `farmaceutico`.

## Capacidades MCP

| Tipo | Nombre / URI | Descripción |
| :--- | :--- | :--- |
| Tool | `diagnosticar` | Evalúa síntomas en Prolog, devuelve diagnósticos con probabilidad, criterios cumplidos, justificación lógica, signos de alarma y referencia. |
| Tool | `recomendar_medicamento` | Devuelve medicamentos seguros con dosis de referencia y descartados con motivo (`contraindicacion`, `alergia`, `interaccion`, `edad`). Refiere si hay signo de alarma. |
| Tool | `verificar_interacciones` | Identifica pares de medicamentos con interacción, gravedad y explicación clínica. |
| Tool | `revisar_existencias` | Consulta existencias por sucursal (o en todas) vía MCP al Servidor 4 (Base de Datos). |
| Tool | `sugerir_alternativa` | Obtiene equivalentes seguros en Prolog y verifica disponibilidad en la sucursal por MCP. |
| Resource | `medicina://enfermedades` | Catálogo de enfermedades con criterios de diagnóstico y exclusión. |
| Resource | `medicina://medicamentos/{principio_activo}` | Ficha farmacológica (indicaciones, contraindicaciones, interacciones, dosis y receta). |
| Resource | `medicina://signos-alarma` | Signos de alarma y destino de referencia (`medico` o `emergencias`). |
| Prompt | `consulta_paciente` | Flujo guiado para encadenar diagnóstico → recomendación → existencias → alternativa. |
| Prompt | `revisar_tratamiento` | Flujo guiado para revisar interacciones del tratamiento actual. |

## Ejecución con Docker Compose

1. Crea un archivo `.env` local (nunca subirlo a Git) con el secreto compartido del equipo:
   ```dotenv
   JWT_SECRET=tu_secreto_compartido
   TAILSCALE_INT2_IP=100.123.155.88
   ```
2. Levanta el servidor:
   ```bash
   cd servidores/medicina
   docker compose --env-file ../../.env up -d --build
   ```
3. Verifica que responde `401` sin token y `200` en `/health`:
   ```bash
   curl -i http://localhost:8001/health
   curl -i http://localhost:8001/mcp
   ```

## Pruebas automatizadas (`pytest`)

Dentro del contenedor Docker (sin necesidad de instalar SWI-Prolog en Windows):
```bash
cd servidores/medicina
docker compose run --rm -e JWT_SECRET=test-secret medicina pytest -v
```

## Prueba con MCP Inspector

1. Genera un token JWT de prueba con rol `farmaceutico` (usando el mismo `JWT_SECRET` de tu `.env`):
   ```bash
   docker compose run --rm -e JWT_SECRET=tu_secreto_compartido medicina python -c "from auth import crear_token_servicio; print(crear_token_servicio(rol='farmaceutico', sub='farm.zona10', sucursal_id=2, ttl_segundos=3600))"
   ```
2. Inicia MCP Inspector:
   ```bash
   npx @modelcontextprotocol/inspector
   ```
3. En la interfaz web del Inspector:
   - **Transport Type:** `Streamable HTTP`
   - **URL:** `http://localhost:8001/mcp` (o `http://100.123.124.123:8001/mcp` vía Tailscale)
   - **Authentication / Custom Header:** `Authorization: Bearer <TOKEN_GENERADO>`
   - Haz clic en **Connect** y verifica las 5 Tools, 3 Resources y 2 Prompts.
