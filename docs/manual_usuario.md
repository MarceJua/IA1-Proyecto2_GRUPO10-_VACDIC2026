# Manual de Usuario y Operación — Robotín (Grupo 10)

Esta guía explica paso a paso cómo configurar las variables de entorno, levantar los servicios distribuidos en Docker Compose por nodo y operar la interfaz web de **Robotín** (`http://localhost:8501`) para los tres roles del sistema (`cliente`, `farmaceutico` y `gerente`).

---

## 1. Requisitos Previos

- **Docker** y **Docker Compose** instalados en cada nodo.
- **Tailscale** activo y conectado a la tailnet del Grupo 10 (véase [`docs/red_tailscale.md`](red_tailscale.md)).
- En `int1-conocimiento`: **Ollama** ejecutándose en el host con el modelo de embeddings descargado (`ollama pull nomic-embed-text`).
- En `int3-citas`: archivo local de credenciales de Google Calendar (`servidores/citas/credentials.json`, nunca versionado en Git).
- En `int4-robotin`: clave de API del proveedor LLM seleccionado (Gemini o Groq) o instancia local de Ollama (`qwen2.5:7b`).

---

## 2. Configuración del Archivo `.env`

Crea un archivo `.env` en la raíz del repositorio a partir de [`.env.example`](../.env.example). **Nunca subas este archivo a Git** (está protegido por `.gitignore` y verificado por el job `ci-base`).

```dotenv
# === 1. Proveedor de Modelo de Lenguaje (Nodo int4-robotin) ===
LLM_PROVIDER=gemini                  # Opciones: gemini | groq | ollama
GEMINI_API_KEY=<TU_API_KEY_GEMINI>
GEMINI_MODEL=gemini-2.5-flash
# GROQ_API_KEY=<TU_API_KEY_GROQ>
# GROQ_MODEL=llama-3.3-70b-versatile
OLLAMA_BASE_URL=http://host.docker.internal:11434
OLLAMA_MODEL=qwen2.5:7b

# === 2. Secreto JWT Compartido (IDÉNTICO en los 4 nodos) ===
JWT_SECRET=<SECRETO_COMPARTIDO_DEL_EQUIPO>
JWT_EXPIRE_MINUTES=30

# === 3. IPs de la Tailnet (Cero hardcoding en servers.yaml) ===
TAILSCALE_INT1_IP=100.123.124.123
TAILSCALE_INT2_IP=100.123.155.88
TAILSCALE_INT3_IP=100.99.118.112

# === 4. Conexiones a Bases de Datos ===
# En int4-robotin: usuario robotin_auth apuntando al PostgreSQL de farmacia (int2-datos)
FARMACIA_DB_URL=postgresql://robotin_auth:<CLAVE_AUTH>@100.123.155.88:5433/farmacia
# En int3-citas: cadena de conexión local para el servidor de citas
CITAS_DB_URL=postgresql://robotin_citas:<CLAVE_CITAS>@bd_citas:5432/citas

# === 5. Timeouts y Google Calendar ===
MCP_TIMEOUT_SECONDS=8
GOOGLE_CREDENTIALS_PATH=./credentials.json
```

> **Importante:** El valor de `JWT_SECRET` debe coincidir exactamente en los 4 nodos para que los tokens firmados por Robotín sean aceptados por los 5 servidores MCP.

---

## 3. Orden de Encendido con Docker Compose por Nodo

Para garantizar que las dependencias entre servidores estén disponibles al iniciar (Medicina y Marketing consumen al Servidor 4 · Base de Datos), sigue estrictamente este orden:

### Paso 1 · Nodo `int2-datos` (Kevin — `100.123.155.88`)

1. Levanta la base de datos `farmacia` (puerto host `:5433`) y aplica los roles/vistas de Capa 3 (`bd/farmacia/roles.sql`):
   ```bash
   cd base_datos_p2/farmacia
   docker compose up -d
   # Aplicar roles.sql (idempotente) tras verificar que PostgreSQL está listo
   docker exec -i robotin-farmacia psql -U postgres -d farmacia -v ON_ERROR_STOP=1 < ../../bd/farmacia/roles.sql
   ```
2. Levanta el **Servidor 4 · Base de Datos** (`:8004/mcp`):
   ```bash
   cd ../../servidores/base_datos
   docker compose --env-file ../../.env up -d --build
   ```
3. Levanta el **Servidor 3 · Marketing** (`:8003/mcp`, consume `:8004/mcp` y monta `models/`):
   ```bash
   cd ../marketing
   docker compose --env-file ../../.env up -d --build
   ```

### Paso 2 · Nodo `int3-citas` (Carlos — `100.99.118.112`)

1. Verifica que `servidores/citas/credentials.json` esté presente localmente.
2. Levanta la base `citas` (con `bd/citas/citas.sql` y RLS activo) junto con el **Servidor 5 · Citas** (`:8005/mcp`):
   ```bash
   cd servidores/citas
   docker compose --env-file ../../.env up -d --build
   ```

### Paso 3 · Nodo `int1-conocimiento` (Rebeca — `100.123.124.123`)

1. Confirma que Ollama esté ejecutándose en el host con el modelo de embeddings:
   ```bash
   ollama pull nomic-embed-text
   ```
2. Levanta el **Servidor 1 · Medicina** (`:8001/mcp`, se conecta por Tailscale al Servidor 4 en `TAILSCALE_INT2_IP`):
   ```bash
   cd servidores/medicina
   docker compose --env-file ../../.env up -d --build
   ```
3. Levanta el **Servidor 2 · Soporte** (`:8002/mcp`, indexa `base_datos_p2/soporte_documentos/`):
   ```bash
   cd ../soporte
   docker compose --env-file ../../.env up -d --build
   ```

### Paso 4 · Nodo `int4-robotin` (Marcelo — `100.84.181.81`)

1. Verifica conectividad y contrato de seguridad (`HTTP 401 Unauthorized` sin token) hacia los 5 endpoints:
   ```bash
   for url in \
     "http://${TAILSCALE_INT1_IP}:8001/mcp" \
     "http://${TAILSCALE_INT1_IP}:8002/mcp" \
     "http://${TAILSCALE_INT2_IP}:8003/mcp" \
     "http://${TAILSCALE_INT2_IP}:8004/mcp" \
     "http://${TAILSCALE_INT3_IP}:8005/mcp"; do
     echo "=== $url ==="
     curl -s -o /dev/null -w "HTTP %{http_code}\n" "$url"
   done
   ```
2. Levanta el cliente **Robotín** (`http://localhost:8501`):
   ```bash
   cd robotin
   docker compose --env-file ../.env up -d --build
   ```
   _(Alternativa en modo desarrollo sin Docker desde la raíz del repositorio: `streamlit run robotin/app.py`.)_

---

## 4. Uso de la Interfaz Web de Robotín (`http://localhost:8501`)

El siguiente diagrama resume el flujo interactivo completo dentro de Robotín, incluyendo el descubrimiento dinámico de tarjetas MCP, la compuerta de confirmación para acciones que modifican datos y el registro de trazas:

```mermaid
flowchart TD
    A["Inicio de sesión por rol (cliente / farmaceutico / gerente)"] --> B["Descubrimiento dinámico de tarjetas MCP (en línea / caído)"]
    B --> C["Usuario envía consulta en pestaña Chat"]
    C --> D["Agente LangGraph selecciona tarjeta y herramienta autorizada"]
    D --> E{"¿La tool está en herramientas_que_modifican_datos?"}
    E -- "Sí" --> F["Pausa obligatoria: muestra tarjeta, tool y argumentos JSON"]
    F --> G{"Decisión del usuario"}
    G -- "Confirmar y ejecutar" --> H["Ejecuta herramienta MCP con Bearer JWT"]
    G -- "Cancelar acción" --> I["Descarta operación (sin modificar BD ni Calendar)"]
    E -- "No (solo lectura)" --> H
    H --> J["Respuesta en Chat y registro en Panel de Trazas y bitacora.jsonl"]
    I --> J
```

### 4.1 Inicio de Sesión por Rol

Al abrir `http://localhost:8501`, Robotín muestra la pantalla de autenticación. Al ingresar usuario y contraseña, valida las credenciales contra `farmacia.usuario_app`, firma un JWT HS256 y descubre automáticamente únicamente las tarjetas y herramientas autorizadas en [`robotin/roles.yaml`](../robotin/roles.yaml).

| Rol                | Usuarios de Ejemplo (BD práctica) | Tarjetas MCP Habilitadas                                  | Alcance Principal                                                                                                                                                   |
| :----------------- | :-------------------------------- | :-------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **`cliente`**      | `cliente15`, `cliente27`          | `soporte`, `base_datos`, `citas`, `marketing`             | Catálogo público, precios y políticas, productos relacionados (sin receta/con stock) y gestión exclusiva de sus propias citas.                                      |
| **`farmaceutico`** | `farm.zona1`, `farm.zona10`       | `medicina`, `soporte`, `base_datos`, `citas`, `marketing` | Apoyo clínico Prolog (diagnóstico, interacciones, alternativas), inventario por sucursal, soporte y agenda/asistencia de su sucursal.                               |
| **`gerente`**      | `gerente`                         | `medicina`, `soporte`, `marketing`, `base_datos`, `citas` | Acceso completo a clínica, reindexación de catálogo, analítica de marketing (K-means, abandono ONNX, campañas), SQL avanzado con `EXPLAIN` y supervisión de agenda. |

### 4.2 Barra Lateral y Estado de Servidores

En la barra lateral izquierda se visualiza en todo momento:

- **Sesión activa:** usuario, rol actual, descripción de permisos y el `cliente_id` o `sucursal_id` bloqueado por sesión.
- **Modelo de lenguaje:** proveedor y modelo activos (ej. `gemini · gemini-2.5-flash`).
- **Controles de sesión:** botones `🧹 Nuevo chat` (limpia el hilo conversacional actual) y `🚪 Salir` (cierra sesión y descarta el JWT).
- **Tarjetas MCP y botón `🔄 Refrescar`:** cada servidor autorizado aparece en verde (`en línea`, con latencia en ms y conteo de Tools, Recursos, Plantillas y Prompts) o en rojo (`caído`, mostrando el motivo del fallo).
- **Herramientas activas:** desplegable con las tools habilitadas para el rol actual, marcando con `⚠️ (confirmación)` aquellas que modifican datos.

![Robotin En Linea](img/07_robotin_en_linea.png)

### 4.3 Chat Multi-Turno y Panel de Trazas

En la pestaña **`💬 Chat`**:

1. Escribe tu consulta en lenguaje natural. Robotín mantiene el contexto entre turnos y puede encadenar varias tarjetas MCP en una misma respuesta (por ejemplo, diagnosticar en `medicina` y consultar existencias en `base_datos`).
2. Debajo de cada respuesta del asistente aparece un bloque desplegable **`🔍 Trazas`** que detalla en orden cronológico:
   - Tarjeta MCP y herramienta invocada.
   - Estado (`🟢 ok`, `✅ confirmado`, `🟡 pendiente_confirmacion`, `⚪ cancelado_usuario`, `🔴 error`) y latencia en milisegundos.
   - Argumentos JSON enviados y resumen del resultado devuelto.
3. En la pestaña **`📋 Bitácora`** se puede consultar el historial consolidado de ejecuciones almacenado en `robotin/bitacora.jsonl` (los clientes y farmacéuticos filtran por defecto sus propias interacciones; el gerente puede ver la bitácora completa).

#### Ejemplos de Consultas por Rol

- **Cliente:** _"¿Cuánto cuesta la Vitamina C y cuál es la política de devoluciones?"_, _"¿Qué productos suelen comprarse junto con Antigripal?"_, _"Muéstrame mis citas próximas"_.
- **Farmacéutico:** _"Paciente con fiebre, congestión nasal y dolor de cabeza, alérgico a la penicilina: evalúa diagnóstico, recomienda medicamento y revisa existencias en Sucursal Zona 10"_, _"Muéstrame la agenda de hoy en mi sucursal"_.
- **Gerente:** _"Evalúa el k óptimo para segmentar a nuestros clientes, dime quiénes tienen mayor riesgo de abandono y propón una campaña de retención"_, _"Explica el plan de ejecución de una consulta de ventas por categoría"_.

![Robotin Roles y Trazas](img/08_robotin_roles_trazas.png)

### 4.4 Compuerta de Confirmación para Acciones que Modifican Datos

Cuando el usuario solicita una operación que modifica datos (`agendar_cita`, `cancelar_cita`, `registrar_asistencia` o `reindexar_catalogo`), Robotín **detiene automáticamente la ejecución** antes de llamar al servidor MCP:

1. Muestra un recuadro de advertencia **`⚠️ Confirmación obligatoria antes de modificar datos`** con el nombre de la tarjeta, la herramienta y el bloque JSON exacto de los parámetros propuestos.
2. Bloquea la caja de texto del chat hasta recibir una decisión explícita del usuario:
   - **`✅ Confirmar y ejecutar`**: envía la solicitud firmada con el JWT al servidor MCP y devuelve el resultado definitivo.
   - **`❌ Cancelar acción`**: descarta la mutación sin tocar la base de datos ni Google Calendar y registra el estado `cancelado_usuario` en las trazas.

![Robotin Confirmacion](img/09_robotin_confirmacion.png)
![Robotin Confirmacion](img/09_robotin_confirmacion2.png)

### 4.5 Panel de Recursos (`📚 Recursos`)

Permite explorar directamente los recursos expuestos por los servidores MCP en línea:

- **Recursos estáticos (`resources/list`):** por ejemplo `soporte://indice`, `bd://vistas`, `citas://politica-cancelacion`, `marketing://reglas-asociacion`. Puedes hacer clic en **`👁️ Abrir`** para inspeccionar su contenido JSON/texto o en **`📎 Adjuntar al chat`** para inyectarlo como contexto en tu próxima pregunta.
- **Plantillas de recursos (`resources/templates/list`):** por ejemplo `medicina://medicamentos/{principio_activo}` o `bd://vistas/{nombre}`. Completa el parámetro en el formulario y pulsa **`👁️ Abrir recurso`** o **`📎 Abrir y adjuntar al chat`**.

### 4.6 Panel de Prompts Guiados (`🧩 Prompts`)

Lista los prompts predefinidos de cada servidor autorizado (como `consulta_paciente`, `atencion_cliente`, `pregunta_a_sql`, `agendar_guiado` o `plan_de_campanas`):

1. Completa los campos requeridos (marcados con `*`).
2. Haz clic en **`🚀 Enviar prompt al agente`**; Robotín resuelve la plantilla en el servidor MCP correspondiente y la envía automáticamente a la pestaña **`💬 Chat`**.

### 4.7 Tolerancia a Fallos

Si uno o más servidores MCP se desconectan o se apagan temporalmente:

- Robotín **no se bloquea**: al refrescar o iniciar sesión, marca únicamente la tarjeta afectada como **`caído`** en rojo en la barra lateral.
- El usuario puede continuar operando con normalidad sobre el resto de tarjetas en línea; si solicita una función del servidor caído, el agente informa claramente la indisponibilidad sin inventar datos.

![Robotin Tolerancia Fallos](img/10_robotin_tolerancia_fallos.png)
