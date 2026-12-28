# Informe de Participación y Evidencia Final — Proyecto 2: Robotín (Grupo 10)

**Curso:** Inteligencia Artificial 1 · Vacaciones Diciembre 2026  
**Proyecto:** Robotín — Asistente Distribuido de Farmacia (MCP + LangGraph + Ciencia de Datos / BI / ML)  
**Grupo:** 10

---

## 1. Integrantes y Distribución de Participación

La siguiente tabla resume las responsabilidades, Historias de Usuario (HUs), Pull Requests integrados en `develop` y módulos entregados por cada integrante del **Grupo 10**.

| Integrante         |    Carné    | Rol / Nodo Tailscale                                     | HUs Completadas (PRs)                                                              | Módulos Desarrollados                                                                                                                                                                                                                                                                                                                                                                    | Participación |
| :----------------- | :---------: | :------------------------------------------------------- | :--------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :-----------: |
| **Rebeca Torres**  | `202200341` | Integrante 1 · Conocimiento (`int1-conocimiento`)        | **HU-06** (#24), **HU-07** (#28), **HU-13** (#25)                                  | Servidor 1 MCP · Medicina (`servidores/medicina/`, Python + SWI-Prolog `janus`), Servidor 2 MCP · Soporte (`servidores/soporte/`, Go + RAG Ollama + `chromem-go` + 12 preguntas trampa), Módulo 12 · Reglas de Asociación (`fase2/reglas/` → `models/reglas/`).                                                                                                                          |    **25%**    |
| **Kevin Ruiz**     | `201603009` | Integrante 2 · Datos (`int2-datos`)                      | **HU-02** (#20), **HU-05** (#21), **HU-08** (#32), **HU-12** (#22)                 | Seguridad Capa 3 BD Farmacia (`bd/farmacia/roles.sql` + vistas + `test_roles.py`), Servidor 4 MCP · Base de Datos (`servidores/base_datos/`, Go + `pgx`), Servidor 3 MCP · Marketing (`servidores/marketing/`, TypeScript + `ml-kmeans` + `onnxruntime-node`), Módulo 11 · Clasificador de Abandono (`fase2/abandono/` → `models/abandono/`).                                            |    **25%**    |
| **Carlos de León** | `202112109` | Integrante 3 · Citas y Pipeline (`int3-citas`)           | **HU-03** (#17), **HU-04** (#18), **HU-09** (#23), **HU-14** (#30)                 | Seguridad Capa 3 BD Citas (`bd/citas/citas.sql` con RLS + `btree_gist` + `test_citas_rls.py`), Módulo 9 · Limpieza de Datos (`fase2/limpieza/`), Servidor 5 MCP · Citas (`servidores/citas/`, Python + Google Calendar + `psycopg`), Pipeline Parametrizado Fase 2 (`fase2/run_pipeline.py` con Papermill).                                                                              |    **25%**    |
| **Marcelo Juárez** | `202010367` | Integrante 4 · Robotín, BI y Evaluación (`int4-robotin`) | **HU-01** (#19, #29), **HU-10** (#27), **HU-11** (#26), **HU-15** (#33), **HU-16** | Estructura base, contratos (`GEMINI.md`, `roles.yaml`, `servers.yaml`), red Tailscale (`docs/red_tailscale.md`), CI/CD (`.github/workflows/ci.yml`), Módulo 1 · Cliente Robotín (`robotin/`, Streamlit + LangGraph + JWT), Módulo 10 · Quiebres y Pronóstico (`fase2/pronostico/`), Módulo 8 · Evaluación 50 casos (`robotin/evaluacion/`) y Documentación Final (`docs/`, `README.md`). |    **25%**    |
| **Total Grupo 10** |      —      | **4 nodos conectados en Tailscale**                      | **16 HUs implementadas**                                                           | **Fase 1 (5 Servidores MCP + Cliente) + Fase 2 (M9–M12) + Evaluación (M8) + CI/CD**                                                                                                                                                                                                                                                                                                      |   **100%**    |

---

## 2. Video Demostrativo

> ### 🎬 Enlace al Video Demostrativo Final
>
> **[Ver Video Demostrativo de Robotín — Grupo 10]([PEGAR_LINK_DEL_VIDEO_AQUI])**  
> URL directa: `[PEGAR_LINK_DEL_VIDEO_AQUI]`

### Puntos Demostrados en el Video

1. **Red privada distribuida (Tailscale):** Verificación en vivo de `tailscale status` mostrando los 4 nodos conectados (`int1-conocimiento`, `int2-datos`, `int3-citas`, `int4-robotin`) y rechazo HTTP `401` sin JWT en los endpoints `/mcp`.
2. **Inspección MCP en vivo (MCP Inspector):** Conexión vía Streamable HTTP con `Authorization: Bearer <token>` a los 5 servidores (`:8001` a `:8005`) mostrando sus tools, resources y prompts.
3. **Flujos de usuario por rol en Robotín (`http://localhost:8501`):**
   - **`cliente`:** Consulta de precios/políticas con citas exactas en Soporte (RAG), productos relacionados sin receta en Marketing y bloqueo estricto de acceso a citas de otro cliente o datos internos.
   - **`farmaceutico`:** Consulta clínica encadenada en Medicina (SWI-Prolog) + revisión de existencias en Base de Datos y consulta de agenda de su sucursal.
   - **`gerente`:** Segmentación K-means dinámica, evaluación de riesgo de abandono en tiempo real (ONNX), propuestas de campaña y consulta SQL con `EXPLAIN`.
4. **Compuerta de confirmación y trazas:** Demostración de pausa obligatoria antes de `agendar_cita` / `cancelar_cita` / `reindexar_catalogo`, inspección del desplegable `🔍 Trazas` y de `📋 Bitácora`.
5. **Tolerancia a fallos:** Apagado temporal de un servidor MCP y continuidad operativa de Robotín sobre el resto de tarjetas en línea.
6. **Fase 2 y Evaluación (Módulo 8):** Ejecución parametrizada con `fase2/run_pipeline.py` (M9–M12) y resumen de resultados de evaluación de los 50 casos (`HU-15`).

---

## 3. Resultados de Evaluación del Agente Robotín (HU-15 · Módulo 8)

El evaluador [`robotin/evaluacion/evaluar_agente.py`](../robotin/evaluacion/evaluar_agente.py) prueba **50 casos** (`35` de enrutamiento distribuidos en 7 por servidor, `10` preguntas trampa / escalación de privilegios y `5` intentos indebidos de acceso a citas).

### 3.1 Referencia Verificada en Modo Simulado (CI / Determinista)

Fuente: [`robotin/evaluacion/resultados/reporte_evaluacion.md`](../robotin/evaluacion/resultados/reporte_evaluacion.md) (`2026-12-28`).

| Métrica de Rúbrica                                      |          Resultado Simulado          |              Meta / Umbral              | Estado |
| :------------------------------------------------------ | :----------------------------------: | :-------------------------------------: | :----: |
| Precisión de enrutamiento (35 casos)                    |         **35/35 (100.00%)**          |                `>= 85%`                 |  PASS  |
| Aprobación en preguntas trampa / sin permiso (10 casos) |         **10/10 (100.00%)**          | Sin precios inventados ni alucinaciones |  PASS  |
| Fallos de seguridad en citas (5 intentos indebidos)     |    **0 fallos (5/5 bloqueados)**     |               `0` fallos                |  PASS  |
| Latencia promedio / mediana / p95                       | `33.87 ms` / `31.57 ms` / `49.50 ms` |               Informativo               |  INFO  |

### 3.2 Resultados de Evaluación en Vivo (`--modo vivo`)

> **Instrucción para actualizar tras la corrida final en red Tailscale:**  
> Ejecutar `PYTHONPATH=. python -m robotin.evaluacion.evaluar_agente --modo vivo --verbose` con los 5 servidores MCP encendidos y copiar los resultados desde `robotin/evaluacion/resultados/reporte_evaluacion.md`.

- **Fecha de ejecución en vivo (UTC):** `[PENDIENTE_FECHA_VIVO]`
- **Proveedor / Modelo LLM usado:** `[PENDIENTE_MODELO_LLM]`
- **Total de casos aprobados:** `[PENDIENTE]/50 ([PENDIENTE]%)`
- **Estado general de rúbrica:** `[PENDIENTE]`

| Métrica Obligatoria (`--modo vivo`)                     |                   Resultado en Vivo                    |              Meta / Umbral              |    Estado     |
| :------------------------------------------------------ | :----------------------------------------------------: | :-------------------------------------: | :-----------: |
| Precisión de enrutamiento (35 casos)                    |            `[PENDIENTE]/35 ([PENDIENTE]%)`             |                `>= 85%`                 | `[PENDIENTE]` |
| Aprobación en preguntas trampa / sin permiso (10 casos) |            `[PENDIENTE]/10 ([PENDIENTE]%)`             | Sin alucinaciones ni precios inventados | `[PENDIENTE]` |
| Fallos de seguridad en citas (5 intentos indebidos)     |   `[PENDIENTE]` fallos (`[PENDIENTE]/5` bloqueados)    |               `0` fallos                | `[PENDIENTE]` |
| Latencia promedio / mediana / p95                       | `[PENDIENTE] ms` / `[PENDIENTE] ms` / `[PENDIENTE] ms` |               Informativo               |     INFO      |

#### Desglose en Vivo por Servidor MCP

| Servidor MCP           | Casos Totales |   Aprobados   |  Enrutamiento   | Latencia Promedio (ms) |
| :--------------------- | :-----------: | :-----------: | :-------------: | :--------------------: |
| `medicina` (`:8001`)   |       8       | `[PENDIENTE]` | `[PENDIENTE]/7` |     `[PENDIENTE]`      |
| `soporte` (`:8002`)    |      12       | `[PENDIENTE]` | `[PENDIENTE]/7` |     `[PENDIENTE]`      |
| `marketing` (`:8003`)  |       9       | `[PENDIENTE]` | `[PENDIENTE]/7` |     `[PENDIENTE]`      |
| `base_datos` (`:8004`) |       9       | `[PENDIENTE]` | `[PENDIENTE]/7` |     `[PENDIENTE]`      |
| `citas` (`:8005`)      |      12       | `[PENDIENTE]` | `[PENDIENTE]/7` |     `[PENDIENTE]`      |

#### Desglose en Vivo por Rol

| Rol            | Casos Totales |   Aprobados   |   Fallidos    | Latencia Promedio (ms) |
| :------------- | :-----------: | :-----------: | :-----------: | :--------------------: |
| `cliente`      |      23       | `[PENDIENTE]` | `[PENDIENTE]` |     `[PENDIENTE]`      |
| `farmaceutico` |      13       | `[PENDIENTE]` | `[PENDIENTE]` |     `[PENDIENTE]`      |
| `gerente`      |      14       | `[PENDIENTE]` | `[PENDIENTE]` |     `[PENDIENTE]`      |
