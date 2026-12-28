# 🤖 Robotín — Asistente Inteligente Distribuido para Farmacia (Grupo 10)

**Proyecto 2 · Inteligencia Artificial 1 · Vacaciones Diciembre 2026**

**Robotín** es un asistente conversacional multi-turno construido sobre **LangGraph**, **Streamlit** y el protocolo **Model Context Protocol (MCP)** sobre **Streamable HTTP (`/mcp`)**. Conecta **5 servidores MCP heterogéneos** (Python, Go y TypeScript) distribuidos en **4 nodos sobre Tailscale**, integra una arquitectura de **seguridad en 3 capas** (`roles.yaml` + JWT HS256 + vistas/RLS en PostgreSQL) y se alimenta de un **pipeline parametrizado de Ciencia de Datos, BI y Machine Learning** (Fase 2: Limpieza, Detección de Quiebres y Pronóstico, Clasificador de Abandono en ONNX y Reglas de Asociación en JSON).

> 🎬 **Video Demostrativo Final:** [Ver demostración en vivo de Robotín](https://drive.google.com/file/d/1ytSNHgm_8ok2_PEMGJ3ZcfMVu1KovodV/view?usp=sharing)

---

## 📚 Documentación del Proyecto

| Documento                                                                  | Contenido                                                                                                                                                                              |
| :------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **[Manual Técnico](docs/manual_tecnico.md)**                               | Arquitectura distribuida (diagrama Mermaid), detalle de los 5 servidores MCP y Robotín, seguridad en 3 capas, métricas de Fase 2, Módulo 8, CI/CD y evidencias de MCP Inspector.       |
| **[Manual de Usuario y Operación](docs/manual_usuario.md)**                | Configuración de `.env`, orden de encendido en Docker Compose por nodo, uso de la UI web (`:8501`), roles, compuerta de confirmación, trazas, recursos, prompts y tolerancia a fallos. |
| **[Informe de Participación y Resultados](docs/informe_participacion.md)** | Integrantes del Grupo 10, HUs y módulos por responsable, enlace al video demostrativo y tabla de resultados de evaluación (`HU-15`).                                                   |
| **[Guía de Red Privada Tailscale](docs/red_tailscale.md)**                 | Configuración de la tailnet del Grupo 10 en Linux y Windows, reglas de firewall y verificación de conectividad entre los 4 nodos.                                                      |

---

## 🌐 Arquitectura Distribuida y Nodos (Tailscale)

| Nodo Tailscale      | Responsable    |   IP Tailscale    | Servicios / Stack                                                                                                                                  |                        Puertos                         |
| :------------------ | :------------- | :---------------: | :------------------------------------------------------------------------------------------------------------------------------------------------- | :----------------------------------------------------: |
| `int1-conocimiento` | Rebeca Torres  | `100.123.124.123` | **Servidor 1 · Medicina** (Python + SWI-Prolog `janus`)<br>**Servidor 2 · Soporte** (Go + RAG Ollama + `chromem-go`)                               |               `:8001/mcp`<br>`:8002/mcp`               |
| `int2-datos`        | Kevin Ruiz     | `100.123.155.88`  | **Servidor 3 · Marketing** (TypeScript + `ml-kmeans` + ONNX)<br>**Servidor 4 · Base de Datos** (Go + `pgx`)<br>PostgreSQL `farmacia` (`roles.sql`) | `:8003/mcp`<br>`:8004/mcp`<br>`:5432` _(host `:5433`)_ |
| `int3-citas`        | Carlos de León | `100.99.118.112`  | **Servidor 5 · Citas** (Python + Google Calendar + `psycopg`)<br>PostgreSQL `citas` (`citas.sql` + RLS + `btree_gist`)                             |        `:8005/mcp`<br>`:5432` _(host `:5434`)_         |
| `int4-robotin`      | Marcelo Juárez |  `100.84.181.81`  | **Robotín Cliente** (Python + LangGraph + Streamlit + LLM)                                                                                         |                        `:8501`                         |

---

## 🔒 Seguridad en 3 Capas

1. **Capa 1 · Robotín ([`robotin/roles.yaml`](robotin/roles.yaml)):** Autenticación `bcrypt` contra `farmacia.usuario_app`, filtrado estricto de servidores y herramientas por rol, aislamiento total del JWT respecto al LLM y compuerta de confirmación obligatoria para `reindexar_catalogo`, `agendar_cita`, `cancelar_cita` y `registrar_asistencia`.
2. **Capa 2 · Servidores MCP (JWT HS256):** Validación obligatoria de `Authorization: Bearer <token>` (HTTP `401` si falta o es inválido) y del encabezado `Origin` (HTTP `403`), tomando `rol`, `cliente_id` y `sucursal_id` únicamente desde los _claims_ firmados.
3. **Capa 3 · PostgreSQL ([`bd/farmacia/roles.sql`](bd/farmacia/roles.sql) y [`bd/citas/citas.sql`](bd/citas/citas.sql)):** Roles de solo lectura con vistas dedicadas (`v_catalogo_publico`, `v_catalogo_completo`, `v_inventario_actual`) en `farmacia`, y **Row-Level Security (`FORCE ROW LEVEL SECURITY`)** más restricción `EXCLUDE USING gist` contra doble reserva en `citas`.

---

## 📊 Resultados Clave (Fase 2 y Evaluación)

- **Módulo 9 · Limpieza (`fase2/limpieza/`):** Limpieza y normalización automatizada con reportes antes/después (141 duplicados exactos y 4 lógicos eliminados, 1,520 fechas corregidas, 117 atípicos tratados).
- **Módulo 10 · Quiebres y Pronóstico (`fase2/pronostico/`):** 8 quiebres estructurales detectados en 4 categorías de contexto; `gradient_boosting` logra **MAE `1.4033`** (`-21.87%` vs. semana anterior y `-4.29%` vs. MA4) en validación temporal.
- **Módulo 11 · Abandono (`models/abandono/`):** Clasificador `bosque` exportado a `modelo_abandono.onnx` con **Precision `0.9737`**, **Recall `0.8810`**, **F1 `0.9250`** y **ROC-AUC `0.9527`**.
- **Módulo 12 · Reglas de Asociación (`models/reglas/`):** FP-Growth exportado a `reglas.json` con **HitRate@5 `78.06%`** (`+8.25%` relativo sobre línea base) y **MRR@5 `0.6743`** (`+35.11%`), con 4 combos comerciales rentables.
- **Módulo 8 · Evaluación (`robotin/evaluacion/`):** Suite de **50 casos** (35 enrutamiento, 10 trampa, 5 seguridad citas) con **100% de aprobación y 0 fallos de seguridad** en modo simulado; lista para corrida en vivo (`--modo vivo`).
- **CI/CD ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):** 13 jobs automatizados validando seguridad `.env`, PostgreSQL RLS/roles, los 5 servidores MCP, Fase 2, Robotín y evaluación.

---

## 🚀 Guía Rápida de Ejecución

1. **Configurar variables locales** (nunca subir `.env` al repositorio):
   ```bash
   cp .env.example .env
   # Definir JWT_SECRET compartido, LLM_PROVIDER/API key, TAILSCALE_INT*_IP y URLs de BD
   ```
2. **Levantar los nodos en orden** (ver detalle completo en [Manual de Usuario](docs/manual_usuario.md)):
   - **`int2-datos`:** `base_datos_p2/farmacia` (+ `bd/farmacia/roles.sql`) → `servidores/base_datos` (`:8004`) → `servidores/marketing` (`:8003`).
   - **`int3-citas`:** `servidores/citas` (`bd_citas` + `:8005` con `credentials.json` local).
   - **`int1-conocimiento`:** Ollama (`nomic-embed-text`) → `servidores/medicina` (`:8001`) → `servidores/soporte` (`:8002`).
   - **`int4-robotin`:**
     ```bash
     cd robotin
     docker compose --env-file ../.env up -d --build
     # Abrir http://localhost:8501
     ```
3. **Ejecutar el Pipeline de Fase 2 (M9–M12):**
   ```bash
   python fase2/run_pipeline.py --db-url "postgresql+psycopg://robotin_gerente:<clave>@<IP_INT2>:5433/farmacia"
   ```
4. **Ejecutar la Evaluación del Agente (50 casos):**
   ```bash
   PYTHONPATH=. python -m robotin.evaluacion.evaluar_agente --modo simulado --verbose
   # O contra los 5 servidores MCP en línea:
   PYTHONPATH=. python -m robotin.evaluacion.evaluar_agente --modo vivo --verbose
   ```
