# Servidor 2 MCP · Tarjeta de Soporte al Cliente (Go + RAG)

- **Responsable:** Integrante 1 · Conocimiento (`int1-conocimiento`)
- **Puerto fijo:** `:8002/mcp` (Streamable HTTP)
- **Lenguaje y bibliotecas:** Go + SDK oficial `github.com/modelcontextprotocol/go-sdk` + embeddings locales de **Ollama (`nomic-embed-text`)** + índice vectorial persistente en disco con **`chromem-go`**.
- **Sin base de datos:** Soporte no se conecta a PostgreSQL; trabaja exclusivamente sobre los documentos en `base_datos_p2/soporte_documentos/` (o la carpeta entregada en calificación).
- **Seguridad (Capa 2):** JWT HS256 obligatorio (`Authorization: Bearer <token>`), HTTP `401` sin token o con token inválido/expirado, validación estricta de `Origin` (`403`) y control por rol (`reindexar_catalogo` expuesto únicamente al rol `gerente`).

## Capacidades MCP

| Tipo | Nombre / URI | Roles | Descripción |
| :--- | :--- | :--- | :--- |
| Tool | `buscar_producto(consulta, k=5)` | Los tres | Búsqueda vectorial en `catalogo.csv` con umbral de similitud y cita exacta (`catalogo.csv · fila N`). |
| Tool | `consultar_precio(producto, presentacion?)` | Los tres | Precio exacto del catálogo con cita de fila; devuelve `encontrado=false` si el producto o presentación no existen (0 precios inventados). |
| Tool | `consultar_politica(pregunta)` | Los tres | Búsqueda RAG sobre políticas `.md` (horarios, devoluciones, receta, pago, lealtad, entregas) con cita de archivo y sección. |
| Tool | `reindexar_catalogo(ruta?)` | Solo `gerente` | Reconstruye el índice vectorial desde disco con Ollama y devuelve conteo de documentos y fragmentos. También ejecutable por CLI (`--reindexar`). |
| Tool | `buscar_en_internet(consulta)` | Los tres | Información general externa marcada explícitamente como fuente externa; rechaza precios o existencias. |
| Resource | `soporte://indice` | Los tres | Fecha de indexación, documentos, fragmentos, modelo de embeddings, tamaño de fragmento y umbrales. |
| Resource | `soporte://documentos` | Los tres | Lista de documentos indexados y su identificador. |
| Resource | `soporte://documentos/{id}` | Los tres | Contenido completo del documento para verificar la fuente citada. |
| Prompt | `atencion_cliente(pregunta)` | Los tres | Responder solo con lo recuperado, citar fuente y decir «no lo sé» ante ausencia de datos. |
| Prompt | `comparar_productos(producto_a, producto_b)` | Los tres | Comparar dos productos del catálogo citando ambas fuentes. |

## Nota conceptual: RAG vs. Fine-tuning

RAG **no entrena ni modifica los pesos del modelo de lenguaje**: los documentos del catálogo y políticas se convierten en embeddings (`nomic-embed-text`) y se guardan en el índice vectorial (`chromem-go`). En cada consulta se recuperan los fragmentos relevantes y se entregan como contexto con cita. Por eso, cuando cambian los precios o llega un catálogo nuevo en calificación, **solo se reindexa** con un comando en segundos, sin reentrenar ningún modelo.

## Ejecución con Docker Compose (Ollama en el host)

1. Asegúrate de tener Ollama corriendo con el modelo de embeddings:
   ```powershell
   ollama pull nomic-embed-text
   ```
2. Levanta el servidor:
   ```powershell
   cd servidores/soporte
   $env:JWT_SECRET = "secreto_compartido_equipo"
   docker compose up -d --build
   ```
3. Reindexar por línea de comandos (por ejemplo, al cambiar el catálogo en calificación):
   ```powershell
   docker compose exec soporte /app/soporte --reindexar
   ```

## Pruebas automatizadas (`go test`)

```bash
cd servidores/soporte
go vet ./...
go test -count=1 -v ./...
```

Incluye verificación automática del conjunto de **12 preguntas trampa** (`preguntas_trampa.json`) con **0 precios inventados**, 100% de exactitud sobre los 19 productos de `catalogo.csv`, pruebas HTTP `401`/`403`, aislamiento de `reindexar_catalogo` solo para `gerente` y reindexación dinámica con un catálogo nuevo.

## Prueba con MCP Inspector

1. Genera un token JWT de prueba (`gerente` para ver las 5 tools, o `cliente` para ver 4):
   ```powershell
   docker compose exec soporte /app/soporte --token gerente --horas 4
   ```
2. Abre MCP Inspector (`npx @modelcontextprotocol/inspector`), agrega el servidor:
   - **Transport:** `Streamable HTTP`
   - **URL:** `http://localhost:8002/mcp` (o `http://100.123.124.123:8002/mcp` vía Tailscale)
   - **Custom Header:** `Authorization` = `Bearer <TOKEN_GENERADO>`
