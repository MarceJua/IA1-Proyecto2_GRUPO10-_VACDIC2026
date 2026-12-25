"""Interfaz web en Streamlit para Robotín (Módulo 1 · Grupo 10).

Ejecutar desde la raíz del repositorio:
    streamlit run robotin/app.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

# Garantiza que `import robotin.*` funcione al ejecutar `streamlit run robotin/app.py`
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import streamlit as st

from robotin.agent import RobotinAgent
from robotin.auth import (
    AuthenticationError,
    UserSession,
    authenticate_user,
    refresh_session_token,
)
from robotin.config import get_role_description, load_env
from robotin.llm import LLMConfigError, create_llm, get_llm_config
from robotin.logger import BitacoraLogger, TraceEntry
from robotin.mcp_client import (
    MCPClientManager,
    render_uri_template,
)

APP_TITLE = "Robotín · Asistente Inteligente de Farmacia"
APP_PURPOSE = (
    "Asistente conversacional multi-turno conectado por MCP (Streamable HTTP) a las tarjetas "
    "de Medicina, Soporte, Marketing, Base de Datos y Citas, aplicando control de acceso por rol."
)


def _init_session_defaults() -> None:
    defaults: dict[str, Any] = {
        "user_session": None,
        "mcp_manager": None,
        "agent": None,
        "bitacora": BitacoraLogger(),
        "chat_history": [],
        "attached_resource": None,
        "opened_resource": None,
        "llm_error": None,
        "llm_label": "",
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _ensure_fresh_session() -> None:
    """Renueva el JWT si está próximo a expirar sin alterar rol ni cliente_id."""
    session: UserSession | None = st.session_state.get("user_session")
    if session is None:
        return
    if session.is_expired(leeway_seconds=60):
        try:
            refreshed = refresh_session_token(session)
            st.session_state["user_session"] = refreshed
            if st.session_state.get("mcp_manager") is not None:
                st.session_state["mcp_manager"].session = refreshed
            if st.session_state.get("agent") is not None:
                st.session_state["agent"].session = refreshed
        except Exception:
            pass


def _bootstrap_authenticated_session(session: UserSession) -> None:
    """Inicializa cliente MCP, descubrimiento de tarjetas y agente LangGraph tras el login."""
    load_env()
    st.session_state["user_session"] = session
    st.session_state["chat_history"] = []
    st.session_state["attached_resource"] = None
    st.session_state["opened_resource"] = None
    st.session_state["llm_error"] = None

    mcp_manager = MCPClientManager(session)
    mcp_manager.discover_sync()
    st.session_state["mcp_manager"] = mcp_manager

    try:
        llm_info = get_llm_config()
        st.session_state["llm_label"] = llm_info.label
        llm = create_llm()
        st.session_state["agent"] = RobotinAgent(
            session=session,
            llm=llm,
            mcp_manager=mcp_manager,
            bitacora=st.session_state["bitacora"],
        )
    except LLMConfigError as exc:
        st.session_state["llm_error"] = str(exc)
        st.session_state["agent"] = None
    except Exception as exc:
        st.session_state["llm_error"] = f"Error inicializando el LLM: {exc}"
        st.session_state["agent"] = None


def _logout() -> None:
    for key in (
        "user_session",
        "mcp_manager",
        "agent",
        "chat_history",
        "attached_resource",
        "opened_resource",
        "llm_error",
    ):
        st.session_state[key] = None if key != "chat_history" else []
    st.rerun()


def _render_login_view() -> None:
    st.title(f"🤖 {APP_TITLE}")
    st.caption(APP_PURPOSE)
    st.divider()

    col_left, col_mid, col_right = st.columns([1, 2, 1])
    with col_mid:
        st.subheader("Iniciar sesión")
        st.markdown(
            "Ingresa tus credenciales registradas en la farmacia. Robotín habilitará "
            "únicamente las tarjetas y herramientas autorizadas para tu rol."
        )

        with st.form("robotin_login_form", clear_on_submit=False):
            username = st.text_input("Usuario", placeholder="ej. cliente15, farm.zona1, gerente")
            password = st.text_input("Contraseña", type="password")
            submitted = st.form_submit_button("Entrar a Robotín", type="primary", use_container_width=True)

        if submitted:
            with st.spinner("Verificando credenciales y descubriendo tarjetas MCP..."):
                try:
                    session = authenticate_user(username, password)
                    _bootstrap_authenticated_session(session)
                    st.rerun()
                except AuthenticationError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"Error inesperado durante la autenticación: {exc}")

        try:
            llm_info = get_llm_config()
            st.info(f"Modelo configurado en entorno: **{llm_info.label}**")
        except Exception as exc:
            st.warning(f"Configuración LLM pendiente: {exc}")


def _render_traces(traces: list[dict[str, Any]]) -> None:
    if not traces:
        return
    with st.expander(f"🔍 Trazas ({len(traces)} evento(s))", expanded=False):
        for idx, tr in enumerate(traces, start=1):
            estado = tr.get("estado", "ok")
            icono = {
                "ok": "🟢",
                "confirmado": "✅",
                "pendiente_confirmacion": "🟡",
                "cancelado_usuario": "⚪",
                "error": "🔴",
            }.get(estado, "🔵")
            tarjeta = tr.get("tarjeta", "sistema")
            tool = tr.get("tool", "-")
            latencia = tr.get("latencia_ms", 0.0)
            st.markdown(
                f"**{idx}. {icono} `{tarjeta}` → `{tool}`** · estado: `{estado}` · `{latencia} ms`"
            )
            args = tr.get("argumentos") or {}
            if args:
                st.code(json.dumps(args, ensure_ascii=False, indent=2), language="json")
            if tr.get("error"):
                st.error(f"Error: {tr['error']}")
            elif tr.get("resultado"):
                st.caption(f"Resultado: {str(tr['resultado'])[:600]}")


def _render_sidebar(session: UserSession, mcp_manager: MCPClientManager) -> None:
    with st.sidebar:
        st.markdown("### 🤖 Robotín")
        st.caption(APP_PURPOSE)
        st.divider()

        st.markdown("#### 👤 Sesión activa")
        st.markdown(f"- **Usuario:** `{session.usuario}`")
        st.markdown(f"- **Rol activo:** `{session.rol}`")
        rol_desc = get_role_description(session.rol, mcp_manager.roles_cfg)
        if rol_desc:
            st.caption(rol_desc)
        if session.cliente_id is not None:
            st.markdown(f"- **Cliente ID:** `{session.cliente_id}` *(bloqueado por sesión)*")
        if session.sucursal_id is not None:
            st.markdown(f"- **Sucursal ID:** `{session.sucursal_id}`")

        st.markdown("#### 🧠 Modelo de lenguaje")
        llm_label = st.session_state.get("llm_label") or "No configurado"
        st.code(llm_label, language="text")

        col_a, col_b = st.columns(2)
        with col_a:
            if st.button("🧹 Nuevo chat", use_container_width=True):
                if st.session_state.get("agent") is not None:
                    st.session_state["agent"].reset()
                st.session_state["chat_history"] = []
                st.session_state["attached_resource"] = None
                st.rerun()
        with col_b:
            if st.button("🚪 Salir", use_container_width=True):
                _logout()

        st.divider()
        hdr_col, btn_col = st.columns([3, 2])
        with hdr_col:
            st.markdown("#### 🛰️ Tarjetas MCP")
        with btn_col:
            if st.button("🔄 Refrescar", use_container_width=True):
                with st.spinner("Consultando tarjetas MCP..."):
                    _ensure_fresh_session()
                    mcp_manager.discover_sync()
                st.rerun()

        if not mcp_manager.statuses:
            st.warning("No hay tarjetas configuradas para este rol.")
        else:
            for status in mcp_manager.statuses.values():
                if status.estado == "en línea":
                    st.success(
                        f"**{status.name}** · `en línea` ({status.latencia_ms:.0f} ms)\n\n"
                        f"Tools: {status.tools_count} · Recursos: {status.resources_count} "
                        f"· Plantillas: {status.templates_count} · Prompts: {status.prompts_count}"
                    )
                else:
                    st.error(
                        f"**{status.name}** · `caído`\n\n"
                        f"{status.error or 'Sin respuesta del servidor'}"
                    )

        with st.expander(f"🛠️ Herramientas activas ({len(mcp_manager.tools)})", expanded=False):
            if not mcp_manager.tools:
                st.caption("No hay herramientas disponibles en este momento.")
            else:
                for tool in mcp_manager.tools.values():
                    badge = " ⚠️ *(confirmación)*" if tool.requires_confirmation else ""
                    st.markdown(f"- `{tool.exposed_name}` ({tool.server_name}){badge}")


def _send_prompt_to_chat(user_text: str, *, origin_label: str | None = None) -> None:
    """Envía un mensaje al agente y actualiza el historial de la UI."""
    agent: RobotinAgent | None = st.session_state.get("agent")
    if agent is None:
        st.error(
            st.session_state.get("llm_error")
            or "El modelo de lenguaje no está disponible. Revisa el archivo .env."
        )
        return

    _ensure_fresh_session()
    attached = st.session_state.get("attached_resource")
    display_user = user_text if not origin_label else f"**[{origin_label}]**\n\n{user_text}"
    if attached:
        display_user += f"\n\n📎 *Recurso adjunto:* `{attached['uri']}` ({attached['server_name']})"

    st.session_state["chat_history"].append({"role": "user", "content": display_user, "traces": []})

    with st.spinner("Robotín está analizando tu solicitud..."):
        try:
            result = agent.send_message(user_text, attached_resource=attached)
            st.session_state["attached_resource"] = None
            st.session_state["chat_history"].append(
                {
                    "role": "assistant",
                    "content": result.response_text,
                    "traces": result.traces,
                }
            )
        except Exception as exc:
            err_msg = f"Ocurrió un error al consultar al modelo de lenguaje: {exc}"
            st.session_state["chat_history"].append(
                {
                    "role": "assistant",
                    "content": err_msg,
                    "traces": [
                        st.session_state["bitacora"].log(
                            TraceEntry(
                                usuario=st.session_state["user_session"].usuario,
                                rol=st.session_state["user_session"].rol,
                                mensaje=user_text,
                                tarjeta="sistema",
                                tool="llm",
                                argumentos={},
                                resultado="",
                                latencia_ms=0.0,
                                error=str(exc),
                                estado="error",
                            )
                        )
                    ],
                }
            )


def _render_chat_tab() -> None:
    agent: RobotinAgent | None = st.session_state.get("agent")

    if st.session_state.get("llm_error"):
        st.warning(
            f"Configuración del LLM incompleta: {st.session_state['llm_error']}. "
            "Puedes seguir inspeccionando tarjetas, recursos y prompts; configura `.env` para chatear."
        )

    attached = st.session_state.get("attached_resource")
    if attached:
        c1, c2 = st.columns([5, 1])
        with c1:
            st.info(
                f"📎 Recurso adjunto al próximo mensaje: **{attached['uri']}** "
                f"(tarjeta `{attached['server_name']}`)"
            )
        with c2:
            if st.button("Quitar adjunto", use_container_width=True):
                st.session_state["attached_resource"] = None
                st.rerun()

    if not st.session_state["chat_history"]:
        st.info(
            "Escribe tu consulta en lenguaje natural. Robotín elegirá y encadenará "
            "automáticamente las tarjetas MCP autorizadas para tu rol."
        )

    for msg in st.session_state["chat_history"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg["role"] == "assistant":
                _render_traces(msg.get("traces") or [])

    # Panel de confirmación obligatoria para herramientas que modifican datos
    has_pending = agent is not None and bool(agent.pending_confirmations)
    if has_pending and agent is not None:
        st.warning("### ⚠️ Confirmación obligatoria antes de modificar datos")
        for item in agent.pending_confirmations:
            tag = "Modifica datos" if item.get("requires_confirmation") else "Consulta asociada"
            st.markdown(
                f"- **Tarjeta:** `{item['server_name']}` · **Herramienta:** `{item['original_name']}` ({tag})"
            )
            st.code(
                json.dumps(item.get("args") or {}, ensure_ascii=False, indent=2),
                language="json",
            )

        btn_confirm, btn_cancel = st.columns(2)
        with btn_confirm:
            if st.button("✅ Confirmar y ejecutar", type="primary", use_container_width=True):
                with st.spinner("Ejecutando acción confirmada..."):
                    _ensure_fresh_session()
                    res = agent.resolve_confirmation(approved=True)
                    st.session_state["chat_history"].append(
                        {
                            "role": "assistant",
                            "content": res.response_text,
                            "traces": res.traces,
                        }
                    )
                st.rerun()
        with btn_cancel:
            if st.button("❌ Cancelar acción", use_container_width=True):
                with st.spinner("Cancelando acción..."):
                    res = agent.resolve_confirmation(approved=False)
                    st.session_state["chat_history"].append(
                        {
                            "role": "assistant",
                            "content": res.response_text,
                            "traces": res.traces,
                        }
                    )
                st.rerun()

    user_input = st.chat_input(
        "Pregúntale a Robotín..." if not has_pending else "Confirma o cancela la acción pendiente para continuar.",
        disabled=has_pending or (agent is None),
    )
    if user_input and user_input.strip():
        _send_prompt_to_chat(user_input.strip())
        st.rerun()


def _render_resources_tab(session: UserSession, mcp_manager: MCPClientManager) -> None:
    st.subheader("📚 Recursos MCP disponibles")
    st.caption(
        "Abre cualquier recurso estático o plantilla (`{id}`) de tus tarjetas permitidas "
        "y adjúntalo directamente a la conversación."
    )

    if not mcp_manager.resources and not mcp_manager.resource_templates:
        st.info(
            "Las tarjetas en línea no expusieron recursos o plantillas para este rol. "
            "Usa 'Refrescar' en la barra lateral si levantaste un servidor recientemente."
        )
        return

    if mcp_manager.resources:
        st.markdown("#### Recursos estáticos (`resources/list`)")
        for idx, res in enumerate(mcp_manager.resources):
            with st.container(border=True):
                st.markdown(f"**{res.name}** · tarjeta `{res.server_name}`")
                st.code(res.uri, language="text")
                if res.description:
                    st.caption(res.description)
                c1, c2 = st.columns(2)
                with c1:
                    if st.button("👁️ Abrir", key=f"open_res_{idx}", use_container_width=True):
                        try:
                            _ensure_fresh_session()
                            content, lat_ms = mcp_manager.read_resource_sync(res.server_name, res.uri)
                            st.session_state["opened_resource"] = {
                                "server_name": res.server_name,
                                "uri": res.uri,
                                "content": content,
                            }
                            st.session_state["bitacora"].log(
                                TraceEntry(
                                    usuario=session.usuario,
                                    rol=session.rol,
                                    mensaje=f"Abrir recurso {res.uri}",
                                    tarjeta=res.server_name,
                                    tool="resources/read",
                                    argumentos={"uri": res.uri},
                                    resultado=content,
                                    latencia_ms=lat_ms,
                                    estado="ok",
                                )
                            )
                        except Exception as exc:
                            st.error(f"No se pudo leer el recurso: {exc}")
                with c2:
                    if st.button("📎 Adjuntar al chat", key=f"attach_res_{idx}", use_container_width=True):
                        try:
                            _ensure_fresh_session()
                            content, _ = mcp_manager.read_resource_sync(res.server_name, res.uri)
                            st.session_state["attached_resource"] = {
                                "server_name": res.server_name,
                                "uri": res.uri,
                                "content": content,
                            }
                            st.success("Recurso adjuntado. Ve a la pestaña Chat para preguntar sobre él.")
                        except Exception as exc:
                            st.error(f"No se pudo adjuntar el recurso: {exc}")

    if mcp_manager.resource_templates:
        st.markdown("#### Plantillas de recursos (`resources/templates/list`)")
        for idx, tpl in enumerate(mcp_manager.resource_templates):
            with st.container(border=True):
                st.markdown(f"**{tpl.name}** · tarjeta `{tpl.server_name}`")
                st.code(tpl.uri_template, language="text")
                if tpl.description:
                    st.caption(tpl.description)

                with st.form(f"tpl_form_{idx}"):
                    values: dict[str, str] = {}
                    for param in tpl.parameters:
                        values[param] = st.text_input(
                            f"Parámetro `{param}`",
                            key=f"tpl_{idx}_{param}",
                            placeholder=f"Valor para {{{param}}}",
                        )
                    col_open, col_att = st.columns(2)
                    open_clicked = col_open.form_submit_button("👁️ Abrir recurso", use_container_width=True)
                    attach_clicked = col_att.form_submit_button(
                        "📎 Abrir y adjuntar al chat",
                        type="primary",
                        use_container_width=True,
                    )

                if open_clicked or attach_clicked:
                    try:
                        uri = render_uri_template(tpl.uri_template, values)
                        _ensure_fresh_session()
                        content, lat_ms = mcp_manager.read_resource_sync(tpl.server_name, uri)
                        payload = {
                            "server_name": tpl.server_name,
                            "uri": uri,
                            "content": content,
                        }
                        st.session_state["opened_resource"] = payload
                        st.session_state["bitacora"].log(
                            TraceEntry(
                                usuario=session.usuario,
                                rol=session.rol,
                                mensaje=f"Abrir plantilla {uri}",
                                tarjeta=tpl.server_name,
                                tool="resources/read",
                                argumentos={"uri": uri, "parametros": values},
                                resultado=content,
                                latencia_ms=lat_ms,
                                estado="ok",
                            )
                        )
                        if attach_clicked:
                            st.session_state["attached_resource"] = payload
                            st.success(
                                f"Recurso `{uri}` adjuntado al chat. Regresa a la pestaña Chat para consultarlo."
                            )
                    except Exception as exc:
                        st.error(f"Error al resolver o leer la plantilla: {exc}")

    opened = st.session_state.get("opened_resource")
    if opened:
        st.divider()
        st.markdown(f"#### Contenido abierto · `{opened['uri']}` (`{opened['server_name']}`)")
        st.code(opened["content"], language="json")
        if st.button("📎 Adjuntar este contenido al chat", key="attach_opened_res"):
            st.session_state["attached_resource"] = opened
            st.success("Recurso adjuntado al próximo mensaje del chat.")


def _render_prompts_tab(session: UserSession, mcp_manager: MCPClientManager) -> None:
    st.subheader("🧩 Prompts MCP guiados")
    st.caption(
        "Selecciona un prompt descubierto de tus tarjetas MCP, completa sus argumentos "
        "y envíalo directamente al agente Robotín."
    )

    if not mcp_manager.prompts:
        st.info("No se descubrieron prompts en las tarjetas MCP actualmente en línea.")
        return

    for idx, prompt in enumerate(mcp_manager.prompts):
        with st.container(border=True):
            st.markdown(f"**`{prompt.name}`** · tarjeta `{prompt.server_name}`")
            if prompt.description:
                st.caption(prompt.description)

            with st.form(f"prompt_form_{idx}"):
                arg_values: dict[str, str] = {}
                for arg in prompt.arguments:
                    req_mark = " *" if arg.get("required") else ""
                    label = f"{arg['name']}{req_mark}"
                    help_txt = arg.get("description") or None
                    arg_values[arg["name"]] = st.text_input(
                        label,
                        help=help_txt,
                        key=f"prompt_{idx}_{arg['name']}",
                    )
                submit_prompt = st.form_submit_button(
                    "🚀 Enviar prompt al agente",
                    type="primary",
                    use_container_width=True,
                )

            if submit_prompt:
                missing = [
                    arg["name"]
                    for arg in prompt.arguments
                    if arg.get("required") and not arg_values.get(arg["name"], "").strip()
                ]
                if missing:
                    st.error(f"Completa los argumentos obligatorios: {', '.join(missing)}")
                else:
                    try:
                        _ensure_fresh_session()
                        started = time.perf_counter()
                        rendered_text, lat_ms = mcp_manager.get_prompt_sync(
                            prompt.server_name,
                            prompt.name,
                            arg_values,
                        )
                        st.session_state["bitacora"].log(
                            TraceEntry(
                                usuario=session.usuario,
                                rol=session.rol,
                                mensaje=f"Prompt MCP {prompt.name}",
                                tarjeta=prompt.server_name,
                                tool=f"prompts/get:{prompt.name}",
                                argumentos=arg_values,
                                resultado=rendered_text,
                                latencia_ms=lat_ms or (time.perf_counter() - started) * 1000.0,
                                estado="ok",
                            )
                        )
                        if rendered_text:
                            _send_prompt_to_chat(
                                rendered_text,
                                origin_label=f"Prompt {prompt.server_name}:{prompt.name}",
                            )
                            st.success("Prompt enviado al agente. Revisa la respuesta en la pestaña Chat.")
                            st.rerun()
                        else:
                            st.warning("El servidor devolvió un prompt vacío.")
                    except Exception as exc:
                        st.error(f"Error al obtener el prompt: {exc}")


def _render_bitacora_tab(session: UserSession) -> None:
    st.subheader("📋 Bitácora de trazas (`robotin/bitacora.jsonl`)")
    bitacora: BitacoraLogger = st.session_state["bitacora"]
    solo_usuario = st.checkbox("Mostrar solo mi usuario", value=(session.rol != "gerente"))
    registros = bitacora.read_recent(
        limit=50,
        usuario=session.usuario if solo_usuario else None,
    )
    if not registros:
        st.info("Aún no hay registros en la bitácora.")
        return

    st.dataframe(
        [
            {
                "Fecha/Hora": r.get("timestamp", ""),
                "Usuario": r.get("usuario", ""),
                "Rol": r.get("rol", ""),
                "Tarjeta": r.get("tarjeta", ""),
                "Tool": r.get("tool", ""),
                "Estado": r.get("estado", ""),
                "Latencia (ms)": r.get("latencia_ms", 0.0),
                "Mensaje": str(r.get("mensaje", ""))[:80],
                "Error": r.get("error") or "",
            }
            for r in reversed(registros)
        ],
        use_container_width=True,
        hide_index=True,
    )


def main() -> None:
    load_env()
    st.set_page_config(
        page_title=APP_TITLE,
        page_icon="🤖",
        layout="wide",
    )
    _init_session_defaults()

    session: UserSession | None = st.session_state.get("user_session")
    if session is None:
        _render_login_view()
        return

    mcp_manager: MCPClientManager = st.session_state["mcp_manager"]
    _render_sidebar(session, mcp_manager)

    st.title(f"🤖 {APP_TITLE}")
    st.caption(
        f"Sesión activa: **{session.usuario}** (`{session.rol}`) · "
        f"Modelo: **{st.session_state.get('llm_label', 'N/D')}**"
    )

    tab_chat, tab_resources, tab_prompts, tab_log = st.tabs(
        ["💬 Chat", "📚 Recursos", "🧩 Prompts", "📋 Bitácora"]
    )
    with tab_chat:
        _render_chat_tab()
    with tab_resources:
        _render_resources_tab(session, mcp_manager)
    with tab_prompts:
        _render_prompts_tab(session, mcp_manager)
    with tab_log:
        _render_bitacora_tab(session)


if __name__ == "__main__":
    main()
