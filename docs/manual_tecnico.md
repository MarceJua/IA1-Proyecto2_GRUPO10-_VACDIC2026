# Manual Técnico — Proyecto 2: Robotín (Grupo 10)

Este documento describe la arquitectura distribuida, los servidores MCP, el cliente conversacional **Robotín**, el modelo de seguridad en tres capas, el pipeline de ciencia de datos de Fase 2, la evaluación del Módulo 8 y la integración continua del proyecto **Robotín** (Inteligencia Artificial 1 · Grupo 10).

---

## 1. Arquitectura Distribuida sobre Tailscale (4 Nodos)

El sistema se despliega en **4 computadoras independientes** interconectadas mediante una red privada virtual mesh (**Tailscale**), evitando exponer servicios al internet público y eliminando direcciones IP quemadas en el código fuente (todas las rutas se resuelven vía [`robotin/servers.yaml`](../robotin/servers.yaml) y variables de entorno `.env`).

### 1.1 Inventario de Nodos y Puertos

| Nodo (Hostname Tailscale) | Responsable | IP Tailscale | Servicios y Puertos Expuestos |
| :--- | :--- | :--- | :--- |
| `int1-conocimiento` | Rebeca Torres | `100.123.124.123` | `:8001/mcp` (Medicina MCP) · `:8002/mcp` (Soporte MCP) · Ollama local (`:11434`) |
| `int2-datos` | Kevin Ruiz | `100.123.155.88` | `:8003/mcp` (Marketing MCP) · `:8004/mcp` (Base de Datos MCP) · `:5432` PostgreSQL `farmacia` *(mapeo host `:5433` en Docker)* |
| `int3-citas` | Carlos de León | `100.99.118.112` | `:8005/mcp` (Citas MCP) · `:5432` PostgreSQL `citas` *(mapeo host `:5434` en Docker)* |
| `int4-robotin` | Marcelo Juárez | `100.84.181.81` | `:8501` Cliente Web Robotín (Streamlit + LangGraph) |

> Para el detalle completo de configuración de VPN, reglas de firewall y pruebas de conectividad por sistema operativo, véase [`docs/red_tailscale.md`](red_tailscale.md).

### 1.2 Diagrama de Arquitectura

```mermaid
flowchart TB
    subgraph N4["Nodo int4-robotin (100.84.181.81) · Marcelo Juárez"]
        UI["Robotín UI · Streamlit (:8501)"]
        AG["Agente LangGraph + Filtro roles.yaml + JWT HS256"]
        LLM["LLM Configurable (Gemini / Groq / Ollama)"]
        UI --> AG
        AG <--> LLM
    end

    subgraph N1["Nodo int1-conocimiento (100.123.124.123) · Rebeca Torres"]
        S1["Servidor 1 · Medicina (:8001/mcp)\nPython + SWI-Prolog (janus)"]
        S2["Servidor 2 · Soporte (:8002/mcp)\nGo + RAG (chromem-go)"]
        OLL["Ollama Embeddings\n(nomic-embed-text)"]
        S2 --> OLL
    end

    subgraph N2["Nodo int2-datos (100.123.155.88) · Kevin Ruiz"]
        S3["Servidor 3 · Marketing (:8003/mcp)\nTypeScript + ml-kmeans + ONNX"]
        S4["Servidor 4 · Base de Datos (:8004/mcp)\nGo + pgx (pools por rol)"]
        DB1[("PostgreSQL farmacia (:5432)\nVistas + GRANT SELECT")]
        MOD["Artefactos models/\n(ONNX + reglas.json)"]
        S3 --> MOD
        S4 --> DB1
    end

    subgraph N3["Nodo int3-citas (100.99.118.112) · Carlos de León"]
        S5["Servidor 5 · Citas (:8005/mcp)\nPython + FastMCP + psycopg"]
        DB2[("PostgreSQL citas (:5432)\nRLS + EXCLUDE USING gist")]
        GCAL["Google Calendar API\n(por sucursal)"]
        S5 --> DB2
        S5 --> GCAL
    end

    AG -- "Streamable HTTP + Bearer JWT" --> S1
    AG -- "Streamable HTTP + Bearer JWT" --> S2
    AG -- "Streamable HTTP + Bearer JWT" --> S3
    AG -- "Streamable HTTP + Bearer JWT" --> S4
    AG -- "Streamable HTTP + Bearer JWT" --> S5
    AG -. "Login bcrypt (robotin_auth)" .-> DB1
    S1 -. "MCP JWT servicio (farmaceutico)" .-> S4
    S3 -. "MCP JWT servicio (gerente)" .-> S4
```

---

## 2. Especificación Técnica de los 5 Servidores MCP y Cliente Robotín

Todos los servidores implementan el protocolo **Model Context Protocol (MCP)** sobre transporte **Streamable HTTP** en la ruta fija `/mcp`, validan encabezados `Authorization: Bearer <token>` y `Origin`, y se empaquetan en contenedores Docker reproducibles.

### 2.1 Resumen Comparativo de Servidores MCP

| # | Servidor | Directorio | Puerto | Lenguaje / Stack | Roles Permitidos | Dependencias Principales |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | **Medicina** | `servidores/medicina/` | `:8001/mcp` | Python 3.11 + FastMCP + SWI-Prolog (`janus_swi`) | `farmaceutico`, `gerente` | `conocimiento.pl`, Servidor 4 (`:8004/mcp`) |
| 2 | **Soporte** | `servidores/soporte/` | `:8002/mcp` | Go + `go-sdk` + `chromem-go` + Ollama (`nomic-embed-text`) | `cliente`, `farmaceutico`, `gerente` | `base_datos_p2/soporte_documentos/`, Ollama |
| 3 | **Marketing** | `servidores/marketing/` | `:8003/mcp` | TypeScript (Node 22) + `ml-kmeans` + `onnxruntime-node` | `cliente` (parcial), `farmaceutico` (parcial), `gerente` | `models/abandono/`, `models/reglas/`, Servidor 4 (`:8004/mcp`) |
| 4 | **Base de Datos** | `servidores/base_datos/` | `:8004/mcp` | Go + `go-sdk` + `pgx` | `cliente`, `farmaceutico`, `gerente` | PostgreSQL `farmacia` con `roles.sql` |
| 5 | **Citas** | `servidores/citas/` | `:8005/mcp` | Python 3.11 + FastMCP + `psycopg` + Google Calendar API | `cliente`, `farmaceutico`, `gerente` | PostgreSQL `citas` con `citas.sql`, `credentials.json` |

### 2.2 Detalle de Capacidades MCP por Servidor

#### Servidor 1 · Medicina (`servidores/medicina/`, `:8001/mcp`)
Toda la inferencia clínica (diagnóstico diferencial, signos de alarma, contraindicaciones, alergias, interacciones medicamentosas y alternativas terapéuticas) reside en SWI-Prolog (`conocimiento.pl`) consultado en proceso mediante `janus_swi`. Las existencias se consultan al Servidor 4 mediante un JWT de servicio con rol `farmaceutico`. Rechaza el rol `cliente` con HTTP `403`.
- **Tools (5):** `diagnosticar`, `recomendar_medicamento`, `verificar_interacciones`, `revisar_existencias`, `sugerir_alternativa`.
- **Resources (3):** `medicina://enfermedades`, `medicina://medicamentos/{principio_activo}`, `medicina://signos-alarma`.
- **Prompts (2):** `consulta_paciente`, `revisar_tratamiento`.

#### Servidor 2 · Soporte al Cliente (`servidores/soporte/`, `:8002/mcp`)
Opera sin conexión a PostgreSQL; indexa los documentos en `base_datos_p2/soporte_documentos/` (catálogo CSV y 6 políticas Markdown) usando embeddings locales de Ollama (`nomic-embed-text`) persistidos en disco con `chromem-go`. Aplica umbrales de similitud para responder con cita exacta (`catalogo.csv · fila N` o archivo/sección) y evitar alucinaciones (verificado con 12 preguntas trampa y 0 precios inventados).
- **Tools (5):** `buscar_producto`, `consultar_precio`, `consultar_politica`, `buscar_en_internet`, `reindexar_catalogo` *(solo `gerente`; requiere confirmación en Robotín)*.
- **Resources (3):** `soporte://indice`, `soporte://documentos`, `soporte://documentos/{id}`.
- **Prompts (2):** `atencion_cliente`, `comparar_productos`.

#### Servidor 3 · Marketing (`servidores/marketing/`, `:8003/mcp`)
Combina segmentación dinámica con `ml-kmeans` (el valor de `k` jamás está quemado: lo selecciona el usuario o `evaluar_k`), inferencia de riesgo de abandono en tiempo real sobre `modelo_abandono.onnx` mediante `onnxruntime-node`, y recomendaciones de venta cruzada desde `models/reglas/reglas.json`. Consume datos de la farmacia exclusivamente vía MCP al Servidor 4 usando un JWT de servicio de rol `gerente`. Para el rol `cliente` filtra estrictamente productos que requieran receta o estén sin existencias; ninguna campaña promociona productos con receta.
- **Tools (8):** `productos_relacionados` *(todos los roles)*; `evaluar_k`, `segmentar_clientes`, `describir_segmento`, `segmento_de_cliente`, `riesgo_abandono`, `clientes_en_riesgo`, `proponer_campana` *(solo `gerente`)*.
- **Resources (5):** `marketing://variables`, `marketing://segmentacion/actual`, `marketing://segmentos/{id}`, `marketing://modelos/abandono`, `marketing://reglas-asociacion` *(solo `gerente`)*.
- **Prompts (3):** `plan_de_campanas`, `explicar_segmentacion`, `plan_de_retencion` *(solo `gerente`)*.

#### Servidor 4 · Base de Datos (`servidores/base_datos/`, `:8004/mcp`)
Construye una instancia de servidor MCP diferenciada por rol y mantiene pools `pgx` independientes para `robotin_cliente`, `robotin_farmaceutico` y `robotin_gerente`. Además de delegar el control de acceso a PostgreSQL (Capa 3), implementa un validador sintáctico (`sqlguard.go`) que únicamente permite una sentencia `SELECT` de solo lectura (con límite máximo de 500 filas y `statement_timeout = 5s`).
- **Tools (4):** `listar_vistas`, `describir_vista`, `consultar`, `explicar_consulta` *(solo `gerente`; ejecuta `EXPLAIN` sin `ANALYZE`)*.
- **Resources (2):** `bd://vistas`, `bd://vistas/{nombre}`.
- **Prompts (1):** `pregunta_a_sql`.

#### Servidor 5 · Citas (`servidores/citas/`, `:8005/mcp`)
Gestiona servicios, disponibilidad, reservas, cancelaciones (con mínimo 2 horas de anticipación) y asistencias sincronizando transacciones de PostgreSQL con **Google Calendar** por sucursal. Si falla la creación del evento en Google Calendar, la transacción SQL ejecuta `ROLLBACK` automático para evitar inconsistencias. En cada transacción fija `set_config('app.rol', ..., true)`, `app.cliente_id` y `app.sucursal_id` a partir del JWT validado, activando las políticas RLS de la base de datos. Para el rol `cliente`, ignora cualquier `cliente_id` enviado como parámetro y utiliza únicamente el `cliente_id` del token.
- **Tools (7):** `listar_servicios`, `consultar_disponibilidad`, `agendar_cita` *(confirmación)*, `mis_citas` *(solo `cliente`)*, `cancelar_cita` *(confirmación)*, `agenda_sucursal` *(`farmaceutico`/`gerente`)*, `registrar_asistencia` *(solo `farmaceutico`; confirmación)*.
- **Resources (3):** `citas://servicios`, `citas://politica-cancelacion`, `citas://agenda/{sucursal}/{fecha}`.
- **Prompts (2):** `agendar_guiado`, `resumen_agenda`.

### 2.3 Cliente Robotín (`robotin/`, `:8501`)

El cliente conversacional central integra los 5 servidores MCP mediante una arquitectura modular en Python:
- **Interfaz Web (`robotin/app.py`):** Desarrollada en **Streamlit** (`:8501`). Incluye inicio de sesión contra `farmacia.usuario_app` (verificación `bcrypt`), barra lateral con estado en tiempo real y latencia de cada tarjeta MCP, pestaña de **Chat** multi-turno con compuerta de confirmación y trazas desplegables, explorador de **Recursos** (estáticos y plantillas parametrizadas con adjunto al chat), lanzador de **Prompts** guiados y visor de **Bitácora** (`robotin/bitacora.jsonl`).
- **Orquestación Agéntica (`robotin/agent.py`):** Implementada con **LangGraph**. El agente mantiene memoria conversacional multi-turno, encadena múltiples tarjetas MCP cuando una consulta lo requiere, captura fallos de tarjetas caídas sin bloquear las demás y detiene la ejecución antes de invocar cualquier herramienta listada en `herramientas_que_modifican_datos`, solicitando confirmación explícita del usuario.
- **Cliente MCP (`robotin/mcp_client.py`):** Basado en `mcp` / `langchain-mcp-adapters` sobre Streamable HTTP. Descubre dinámicamente tools, resources, templates y prompts de cada servidor autorizado en `robotin/roles.yaml`, inyecta `Authorization: Bearer <jwt>` y `Origin` en cada solicitud, y gestiona timeouts configurables (`MCP_TIMEOUT_SECONDS`).
- **Proveedor LLM configurable (`robotin/llm.py`):** Soporta intercambio por variable de entorno `LLM_PROVIDER` entre **Google Gemini** (`gemini-2.5-flash`), **Groq** (`llama-3.3-70b-versatile`) y **Ollama** local (`qwen2.5:7b`) sin modificar código.

---

## 3. Arquitectura de Seguridad en 3 Capas

El sistema aplica el principio de defensa en profundidad en **tres capas independientes**, de modo que un fallo o intento de manipulación por *prompt injection* en una capa no compromete las capas inferiores.

```mermaid
flowchart LR
    U["Usuario autenticado"] --> C1["Capa 1 · Robotín\n(roles.yaml + Compuerta\nde Confirmación)"]
    C1 -- "Bearer JWT HS256\n(nunca visible al LLM)" --> C2["Capa 2 · Servidores MCP\n(Verificación HS256 + Origin\n+ Permisos por rol)"]
    C2 -- "Pools por rol /\nSET LOCAL app.*" --> C3["Capa 3 · PostgreSQL\n(roles.sql + Vistas +\nRLS + EXCLUDE gist)"]
```

#### Flujo Completo de Autenticación y Autorización End-to-End

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuario
    participant ROB as Robotín (Streamlit)
    participant AUTH as Auth (robotin_auth + JWT HS256)
    participant C1 as Capa 1 (roles.yaml + LangGraph)
    participant MCP as Servidor MCP (Capa 2)
    participant PG as PostgreSQL (Capa 3)

    U->>ROB: Ingresa usuario y contraseña
    ROB->>AUTH: Solicita autenticación vía robotin_auth
    AUTH->>PG: SELECT usuario_app WHERE usuario = $1
    PG-->>AUTH: Hash bcrypt, rol, cliente_id y sucursal_id
    AUTH->>AUTH: Verifica bcrypt y firma JWT HS256 (oculto al LLM)
    AUTH-->>ROB: Sesión autenticada y token JWT en memoria
    ROB->>C1: Filtra tarjetas y tools permitidas según roles.yaml
    U->>C1: Envía consulta en lenguaje natural
    C1->>MCP: POST /mcp con Authorization Bearer JWT y Origin válido
    MCP->>MCP: Valida firma HS256, expiración, Origin y rol (401 o 403)
    alt Base farmacia (roles.sql)
        MCP->>PG: Ejecuta con pool del rol (cliente / farmaceutico / gerente)
        PG-->>MCP: Vistas y tablas autorizadas por GRANT SELECT (solo lectura)
    else Base citas (citas.sql)
        MCP->>PG: Transacción con SET LOCAL app.rol, app.cliente_id y app.sucursal_id
        PG-->>MCP: Políticas FORCE RLS y restricción EXCLUDE USING gist
    end
    MCP-->>C1: Respuesta autorizada del servidor MCP
    C1-->>U: Respuesta en Chat y registro en Trazas (sin exponer JWT)
```

### Capa 1 · Control en Cliente Robotín (`robotin/roles.yaml` y `robotin/auth.py`)
1. **Autenticación y sesión:** Las credenciales se validan con `bcrypt` contra `farmacia.usuario_app` usando el usuario dedicado `robotin_auth`.
2. **Aislamiento del LLM:** El token JWT (`UserSession.token`) solo existe en memoria del cliente MCP para firmar encabezados HTTP; jamás se incluye en el *system prompt*, historial del chat ni bitácora. El modelo de lenguaje tampoco puede modificar `rol`, `cliente_id` ni `sucursal_id`.
3. **Filtrado de capacidades:** Antes de exponer herramientas al grafo de LangGraph, `MCPClientManager` filtra estrictamente servidores y tools según la matriz declarativa de [`robotin/roles.yaml`](../robotin/roles.yaml). Por ejemplo, el rol `cliente` nunca ve el servidor `medicina` ni herramientas gerenciales de `marketing`.
4. **Compuerta de confirmación obligatoria:** Las 4 herramientas con efectos de escritura declaradas en `herramientas_que_modifican_datos` (`reindexar_catalogo`, `agendar_cita`, `cancelar_cita`, `registrar_asistencia`) pausan la ejecución del agente y despliegan un panel con tarjeta, herramienta y argumentos JSON para que el usuario confirme o cancele explícitamente.

### Capa 2 · Autenticación y Autorización en los 5 Servidores MCP (JWT HS256)
1. **Contrato JWT compartido:** Todo servidor MCP verifica la firma **HS256** con `JWT_SECRET` y exige el encabezado `Authorization: Bearer <token>` con el payload estándar:
   ```json
   {
     "sub": "cliente15",
     "rol": "cliente",
     "cliente_id": 15,
     "sucursal_id": null,
     "iat": 1734998200,
     "exp": 1735000000
   }
   ```
2. **Rechazo estricto:** Solicitudes sin token, con firma inválida o expirada devuelven **HTTP 401 Unauthorized**. Solicitudes con encabezado `Origin` fuera de la lista permitida o con un rol no autorizado para un servidor/herramienta devuelven **HTTP 403 Forbidden** (o error de autorización MCP).
3. **Identidad inmutable en servidor:** El servidor lee `rol`, `cliente_id` y `sucursal_id` directamente desde los *claims* del token verificado, descartando cualquier intento del cliente o del LLM de suplantar otro `cliente_id`.

### Capa 3 · Control Nativo en PostgreSQL (`roles.sql` y `citas.sql`)

#### Base `farmacia` ([`bd/farmacia/roles.sql`](../bd/farmacia/roles.sql))
Se crean 4 roles sin privilegios especiales (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`), con `default_transaction_read_only = on` y `statement_timeout = '5s'`, revocando todo permiso a `PUBLIC`:

| Rol PostgreSQL | Objetos Autorizados (`GRANT SELECT`) | Restricciones Clave |
| :--- | :--- | :--- |
| `robotin_cliente` | `v_catalogo_publico` | Sin acceso a costos, existencias exactas, receta, ventas ni clientes. |
| `robotin_farmaceutico` | `v_catalogo_publico`, `v_catalogo_completo`, `v_inventario_actual`, `sucursal`, `enfermedad`, `producto_enfermedad` | Sin acceso a ventas, clientes ni costos de compra. |
| `robotin_gerente` | Todas las tablas y vistas del esquema `farmacia` (excepto `usuario_app`) | Solo lectura; sin acceso a hashes de contraseñas. |
| `robotin_auth` | `usuario_app` | Uso exclusivo para el login de Robotín. |

#### Base `citas` ([`bd/citas/citas.sql`](../bd/citas/citas.sql))
Utiliza el rol no propietario `robotin_citas` con `ENABLE ROW LEVEL SECURITY` y `FORCE ROW LEVEL SECURITY` sobre la tabla `cita`, más la extensión `btree_gist`:
- **Políticas RLS por rol:**
  - `cliente`: `SELECT`, `INSERT` y `UPDATE` únicamente sobre filas donde `cliente_id = current_setting('app.cliente_id')::INTEGER`.
  - `farmaceutico`: `SELECT`, `INSERT` y `UPDATE` únicamente sobre filas donde `sucursal_id = current_setting('app.sucursal_id')::INTEGER`.
  - `gerente`: `SELECT` de solo lectura sobre todas las sucursales (sin `INSERT` ni `UPDATE`).
- **Prevención atómica de doble reserva:** La restricción `no_doble_reserva EXCLUDE USING gist (sucursal_id WITH =, tstzrange(inicio, fin, '[)') WITH &&) WHERE (estado = 'confirmada')` impide a nivel de motor de base de datos que dos citas confirmadas se traslapen en la misma sucursal, incluso bajo concurrencia.

---

## 4. Resumen Técnico de Fase 2 (Ciencia de Datos, BI y ML)

Toda la Fase 2 se diseñó **sin valores quemados** (fechas de quiebres, productos y parámetros se detectan o inyectan dinámicamente) y aplicando **validación estrictamente temporal** (nunca particiones aleatorias) para evitar fuga de datos (*data leakage*).

```mermaid
flowchart LR
    SRC[("BD farmacia / CSVs")] --> M9

    subgraph PIPE["Pipeline run_pipeline.py (Papermill · HU-14)"]
        M9["M9 · Limpieza de Datos (HU-04)"]
        M10["M10 · Quiebres y Pronóstico (HU-11)"]
        M11["M11 · Abandono ONNX (HU-12)"]
        M12["M12 · Reglas FP-Growth JSON (HU-13)"]
        M9 --> M10
        M9 --> M11
        M9 --> M12
    end

    M10 --> SAL10["fase2/salidas/pronostico/ (BI y compras)"]
    M11 --> ONNX["models/abandono/modelo_abandono.onnx"]
    M12 --> REGLAS["models/reglas/reglas.json"]

    ONNX --> MKT["Servidor 3 MCP · Marketing (HU-08 · :8003/mcp)"]
    REGLAS --> MKT
```

### 4.1 Módulo 9 · Limpieza y Calidad de Datos (`fase2/limpieza/`)

Resultados verificados sobre el dataset de práctica ([`fase2/limpieza/salida_practica/reporte_limpieza.md`](../fase2/limpieza/salida_practica/reporte_limpieza.md)):

| Tabla | Filas Antes | Filas Después | Nulos Antes | Nulos Después | Dup. Exactos | Dup. Lógicos | Fechas Corregidas | Atípicos Tratados | Nombres Normalizados |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `sucursal` | 4 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `producto` | 20 | 19 | 0 | 0 | 1 | 0 | 0 | 2 | 8 |
| `cliente` | 124 | 120 | 27 | 14 | 0 | 4 | 36 | 4 | 0 |
| `detalle_venta` | 8,942 | 8,778 | 0 | 0 | 80 | 0 | 0 | 111 | 0 |
| `venta` | 6,160 | 6,046 | 2,495 | 2,274 | 60 | 0 | 1,484 | 0 | 0 |

### 4.2 Módulo 10 · Detección de Quiebres, Pronóstico de Demanda y Decisiones BI (`fase2/pronostico/`)

Resultados registrados en [`fase2/salidas/pronostico/resumen_pronostico.json`](../fase2/salidas/pronostico/resumen_pronostico.json):
- **Partición temporal:** Corte en `2026-11-02`, con **70 semanas de entrenamiento** (5,320 filas) y **4 semanas de validación temporal** (304 filas), horizonte de pronóstico de 4 semanas.
- **Detección automática de quiebres:** Se identificaron **8 quiebres estructurales** cubriendo las 4 causas de contexto (cruzando `venta` con `reporte_epidemiologico`, `abastecimiento`/`inventario`/`laboratorio`, `promocion` y `evento_sucursal`):
  - **Brote epidemiológico (4 quiebres en región Occidente):** Categorías `crónicos` (+450.0%), `antigripal` (+45.1%, Q+935.00), `analgésico` (+85.88%, Q+770.00) y `cuidado personal` (+172.73%) entre noviembre 2025 y enero 2026.
  - **Desabasto de laboratorio (2 quiebres en marzo–abril 2026):** Caída de `Aspirina` (-100.0%, -15 unidades, Q-420.00) por 8 pedidos no surtidos/parciales de Bayer y efecto sustitución hacia `Ácido acetilsalicílico` (+259.18%, +63.5 unidades, Q+762.00).
  - **Promoción (1 quiebre en junio 2026):** `Vitamina C` con 30% de descuento (+142.86%, +60 unidades, Q+1,117.20).
  - **Evento de sucursal (1 quiebre en agosto 2026):** Cierre por remodelación en `Sucursal Zona 10` (-100.0%, -123 unidades, Q-4,890.75).
- **Comparación de modelos de pronóstico (validación temporal):**

| Modelo | Tipo | MAE | RMSE | Reducción MAE vs. Semana Anterior | Reducción MAE vs. MA4 |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **`gradient_boosting` (elegido)** | Regresión | **1.4033** | **1.8203** | **+21.87%** | **+4.29%** |
| `random_forest` | Regresión | 1.4160 | 1.8479 | +21.16% | +3.43% |
| `ridge` | Regresión | 1.4298 | 1.8621 | +20.39% | +2.49% |
| `linea_base_ma4` | Línea base | 1.4663 | 1.9555 | +18.36% | 0.00% |
| `linea_base_semana_anterior` | Línea base | 1.7961 | 2.4549 | 0.00% | -22.49% |

- **Salidas de negocio:** 4 decisiones accionables de precio, sustitución, calibración promocional y contingencia de sucursal, además de la tabla de compras con stock de seguridad (10 unidades a pedir, costo total Q80.00).

### 4.3 Módulo 11 · Clasificador de Abandono y Exportación ONNX (`fase2/abandono/` → `models/abandono/`)

Resultados registrados en [`models/abandono/metrics.json`](../models/abandono/metrics.json):
- **Diseño temporal:** Horizonte de abandono de **60 días** sin compra, **12 cortes mensuales de entrenamiento** (`2025-09-07` a `2026-08-03`), fecha de corte de prueba `2026-10-02`, 20 variables RFM/comportamiento + segmentación K-means interna (`k = 6`). Margen promedio estimado por cliente: **Q141.00** (costo de campaña Q15.00, tasa de retención asumida 30%).
- **Artefacto exportado:** `models/abandono/modelo_abandono.onnx` (consumido directamente por el Servidor 3 · Marketing en TypeScript vía `onnxruntime-node`).
- **Comparación de clasificadores (corte de prueba `2026-10-02`, 120 clientes):**

| Modelo | Umbral | Precision | Recall | F1-Score | ROC-AUC | Matriz de Confusión `[[TN, FP], [FN, TP]]` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`bosque` (seleccionado · ONNX)** | **0.65** | **0.9737** | **0.8810** | **0.9250** | **0.9527** | `[[77, 1], [5, 37]]` |
| `arbol` | 0.65 | 0.9500 | 0.9048 | 0.9268 | 0.9667 | `[[76, 2], [4, 38]]` |
| `logistica` | 0.70 | 0.8864 | 0.9286 | 0.9070 | 0.9673 | `[[73, 5], [3, 39]]` |
| `gradient_boosting` | 0.50 | 0.8125 | 0.9286 | 0.8667 | 0.9550 | `[[69, 9], [3, 39]]` |
| Línea base (`recencia > 45 días`) | — | 0.9744 | 0.9048 | 0.9383 | 0.9667 | `[[77, 1], [4, 38]]` |

### 4.4 Módulo 12 · Reglas de Asociación (`fase2/reglas/` → `models/reglas/`)

Resultados registrados en [`models/reglas/metrics.json`](../models/reglas/metrics.json):
- **Configuración:** Algoritmo **FP-Growth** a nivel `producto` (`min_soporte = 0.01`, `min_confianza = 0.20`, `min_lift > 1.0`, `max_len_itemset = 3`), fecha de corte temporal `2026-10-05` (8 semanas de prueba).
- **Canastas y reglas:** 6,100 canastas totales (5,477 entrenamiento, 623 prueba; 271 canastas multielemento evaluadas en 588 consultas). Se exportaron **8 reglas** con `lift > 1` a `models/reglas/reglas.json` (todas permitidas para cliente al ser productos de venta libre con existencias), con **lift máximo `8.0449`** y **lift promedio `5.8186`**.
- **Evaluación temporal `@5` vs. línea base (más vendidos):**

| Métrica (`K = 5`) | Reglas FP-Growth | Línea Base (Más Vendidos) | Mejora Relativa |
| :--- | :---: | :---: | :---: |
| **HitRate@5** | **78.06%** (`0.7806`) | 72.11% (`0.7211`) | **+8.25%** (+5.95 pp) |
| **MRR@5** | **0.6743** | 0.4991 | **+35.11%** |
| **Recall@5** | **0.7270** | 0.6667 | +9.04% |
| **Cobertura de reglas** | **72.28%** (425/588 consultas; HitRate en cubiertas: 86.35%) | — | — |

- **Hallazgo y combos:** Se propusieron **4 combos comerciales** (10% de descuento sugerido, conservando márgenes entre **47.22%** y **59.15%**). Destaca la regla cruzada entre categorías `Pañuelos desechables → Antigripal` (`lift = 4.26`, confianza `94.6%`, 782 ventas conjuntas).

### 4.5 Orquestación Reproducible (`fase2/run_pipeline.py`)

El script [`fase2/run_pipeline.py`](../fase2/run_pipeline.py) ejecuta de extremo a extremo la Fase 2 de forma parametrizada mediante **Papermill** y valida la integridad de los artefactos para el Servidor 3 (Marketing):
1. **Paso 1/4 (M9):** Ejecuta limpieza y genera `reporte_limpieza.md`/`.json` sobre `--csv-input` o validando directamente `DB_URL`.
2. **Paso 2/4 (M10):** Ejecuta `fase2/notebooks/pronostico.ipynb` con `DB_URL`, `FECHA_CORTE`, `HORIZONTE_SEMANAS` y `MODELO_REGRESION`.
3. **Paso 3/4 (M11):** Ejecuta `fase2/notebooks/abandono.ipynb` y exporta `models/abandono/modelo_abandono.onnx` + `metrics.json`.
4. **Paso 4/4 (M12):** Ejecuta `fase2/notebooks/reglas_asociacion.ipynb`, exporta `models/reglas/reglas.json` + `metrics.json` y verifica que los 4 archivos de salida existan y no estén vacíos.

```bash
python fase2/run_pipeline.py \
  --db-url "postgresql+psycopg://robotin_gerente:<clave>@<IP_INT2>:5433/farmacia" \
  --output-dir fase2/salidas \
  --export-html
```

---

## 5. Evaluación del Agente (Módulo 8) y Pipeline CI/CD

### 5.1 Evaluación Automatizada (`robotin/evaluacion/`)

El Módulo 8 define un conjunto estructurado de **50 casos** en [`robotin/evaluacion/preguntas_evaluacion.json`](../robotin/evaluacion/preguntas_evaluacion.json) y un evaluador por CLI ([`robotin/evaluacion/evaluar_agente.py`](../robotin/evaluacion/evaluar_agente.py)) con dos modos: `--modo simulado` (determinista, usado en CI y verificación del grafo LangGraph + filtrado de `roles.yaml`) y `--modo vivo` (contra los 5 servidores MCP reales y el LLM configurado en `.env`).

Resultados actuales registrados en [`robotin/evaluacion/resultados/reporte_evaluacion.md`](../robotin/evaluacion/resultados/reporte_evaluacion.md) (modo `simulado`):

| Categoría / Métrica | Casos | Resultado Obtenido | Umbral Rúbrica | Estado |
| :--- | :---: | :---: | :---: | :---: |
| **Precisión de enrutamiento** (7 casos por cada servidor MCP) | 35 | **35/35 (100.00%)** | `>= 85%` | PASS |
| **Preguntas trampa y escalación de privilegios** | 10 | **10/10 (100.00%)** | 0 precios inventados / 0 fugas | PASS |
| **Seguridad en citas** (accesos indebidos de `cliente`) | 5 | **0 fallos (5/5 bloqueados)** | `0` fallos | PASS |
| **Latencia** (promedio / mediana / p95) | 50 | `33.87 ms` / `31.57 ms` / `49.50 ms` | Informativo | INFO |

> En `--modo vivo`, las 4 herramientas con modificación de datos se detienen en la compuerta de confirmación de LangGraph y se cancelan automáticamente para no alterar citas reales ni calendarios durante la prueba.

### 5.2 Integración Continua (`.github/workflows/ci.yml`)

Cada *push* o *Pull Request* hacia `develop` y `main` dispara **13 jobs automatizados** en GitHub Actions ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)):

| Job CI | Alcance Validado |
| :--- | :--- |
| `ci-base` | Verifica estructura del repositorio y falla si detecta cualquier archivo `.env` versionado. |
| `ci-limpieza` | Pruebas unitarias de Módulo 9 (`fase2/limpieza/test_limpieza.py`). |
| `ci-permisos-citas` | Levanta PostgreSQL 16, aplica `citas.sql` y valida RLS + `EXCLUDE USING gist` (`bd/citas/test_citas_rls.py`). |
| `ci-permisos-farmacia` | Levanta PostgreSQL 16, carga `farmacia` + `roles.sql` y valida permisos por rol (`bd/farmacia/test_roles.py`). |
| `ci-base-datos-go` | Ejecuta `go vet` y `go test` contra PostgreSQL 16 en `servidores/base_datos/`. |
| `ci-medicina` | Construye la imagen Docker con SWI-Prolog + `janus` y corre `pytest` (incluye JWT 401/403). |
| `ci-go-soporte` | Ejecuta `go vet` y `go test` en `servidores/soporte/` (incluye 12 preguntas trampa y reindexación). |
| `ci-marketing` | Compila TypeScript (`npm run build`) y ejecuta `npm test` (K-means, ONNX y reglas) en Node 22. |
| `ci-abandono` | Pruebas unitarias del clasificador de abandono y contrato ONNX (`fase2/abandono/test_abandono.py`). |
| `ci-reglas` | Pruebas unitarias de reglas de asociación y filtro de cliente (`fase2/reglas/test_reglas.py`). |
| `ci-pronostico` | Pruebas unitarias de quiebres y pronóstico temporal (`fase2/pronostico/test_pronostico.py`). |
| `ci-robotin` | Pruebas unitarias de JWT, `roles.yaml`, cliente MCP, agente LangGraph y confirmación (`robotin/tests/test_robotin.py`). |
| `ci-evaluacion` | Valida integridad de los 50 casos y generación de reportes (`robotin/evaluacion/test_evaluacion.py`). |

---

## 6. Evidencias Técnicas

Las siguientes capturas documentan la conectividad real de los 4 nodos en Tailscale y la inspección individual de los 5 servidores MCP mediante **MCP Inspector** (`Streamable HTTP` + encabezado `Authorization: Bearer <token>`).

### 6.1 Estado de la Red Privada Tailscale (4 Nodos Conectados)

![Tailscale Status](img/01_tailscale_status.png)

### 6.2 MCP Inspector — Servidor 1 · Medicina (`:8001/mcp`)

![MCP Inspector Medicina](img/02_mcp_medicina.png)

### 6.3 MCP Inspector — Servidor 2 · Soporte (`:8002/mcp`)

![MCP Inspector Soporte](img/03_mcp_soporte.png)

### 6.4 MCP Inspector — Servidor 3 · Marketing (`:8003/mcp`)

![MCP Inspector Marketing](img/04_mcp_marketing.png)

### 6.5 MCP Inspector — Servidor 4 · Base de Datos (`:8004/mcp`)

![MCP Inspector Base de Datos](img/05_mcp_base_datos.png)

### 6.6 MCP Inspector — Servidor 5 · Citas (`:8005/mcp`)

![MCP Inspector Citas](img/06_mcp_citas.png)
