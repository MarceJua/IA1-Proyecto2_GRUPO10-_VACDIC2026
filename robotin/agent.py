"""Agente multi-turno de Robotín con LangGraph, confirmación obligatoria y bitácora.

Características:
- Grafo LangGraph (`StateGraph`) que elige y encadena herramientas MCP automáticamente.
- Pausa obligatoria antes de ejecutar cualquier herramienta listada en
  `herramientas_que_modifican_datos` de `robotin/roles.yaml`.
- Nunca expone el token JWT al modelo ni permite al modelo alterar `rol` o `cliente_id`.
- Registra cada invocación y evento en `robotin/bitacora.jsonl` y devuelve trazas
  estructuradas para la interfaz web.
"""

from __future__ import annotations

import operator
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from robotin.auth import UserSession
from robotin.config import get_role_description, requires_confirmation, strip_tool_prefix
from robotin.logger import BitacoraLogger, TraceEntry
from robotin.mcp_client import MCPClientManager


def extract_text_content(content: Any) -> str:
    """Extrae texto plano de `AIMessage.content` (string o lista de bloques Gemini/LangChain)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            elif hasattr(item, "text") and getattr(item, "text"):
                parts.append(str(item.text))
        return "\n".join(parts).strip()
    return str(content)


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    pending_confirmations: list[dict[str, Any]]
    turn_traces: Annotated[list[dict[str, Any]], operator.add]
    iteration_count: int
    current_user_message: str
    approval_action: str | None


@dataclass
class AgentTurnResult:
    """Resultado de un turno de conversación o resolución de confirmación."""

    response_text: str
    traces: list[dict[str, Any]] = field(default_factory=list)
    pending_confirmations: list[dict[str, Any]] = field(default_factory=list)
    requires_confirmation: bool = False


class RobotinAgent:
    """Orquestador conversacional multi-turno de Robotín sobre LangGraph."""

    def __init__(
        self,
        session: UserSession,
        llm: Any,
        mcp_manager: MCPClientManager,
        *,
        bitacora: BitacoraLogger | None = None,
        max_iterations: int = 8,
    ) -> None:
        self.session = session
        self.llm = llm
        self.mcp_manager = mcp_manager
        self.bitacora = bitacora or BitacoraLogger()
        self.max_iterations = max(1, int(max_iterations))

        self.messages: list[BaseMessage] = []
        self.pending_confirmations: list[dict[str, Any]] = []
        self._last_user_message: str = ""
        self._graph = self._build_graph()

    def _build_system_prompt(self) -> str:
        """Construye las instrucciones del sistema (sin exponer jamás el token JWT)."""
        ctx = self.session.public_context()
        rol_desc = get_role_description(self.session.rol, self.mcp_manager.roles_cfg)

        online = [
            f"- {s.name} ({s.descripcion}): {s.tools_count} herramienta(s)"
            for s in self.mcp_manager.statuses.values()
            if s.estado == "en línea"
        ]
        offline = [
            f"- {s.name} ({s.descripcion}): NO DISPONIBLE ({s.error or 'caído'})"
            for s in self.mcp_manager.statuses.values()
            if s.estado != "en línea"
        ]

        online_block = "\n".join(online) if online else "- Ninguna tarjeta está en línea en este momento."
        offline_block = "\n".join(offline) if offline else "- Ninguna."

        extra_role_note = ""
        if ctx["rol"] == "cliente":
            extra_role_note = (
                "El usuario es un cliente autenticado. Su identidad (cliente_id) se aplica "
                "automáticamente en el servidor desde su sesión; nunca solicites ni inventes "
                "datos de otros clientes."
            )
        elif ctx["rol"] == "farmaceutico":
            extra_role_note = (
                f"El usuario es farmacéutico asignado a la sucursal ID {ctx['sucursal_id']}. "
                "No tiene acceso a información financiera de ventas, costos ni analítica gerencial."
            )
        elif ctx["rol"] == "gerente":
            extra_role_note = (
                "El usuario es gerente con acceso de análisis, soporte (incluida reindexación), "
                "marketing, base de datos, medicina y supervisión de agenda."
            )

        return (
            "Eres Robotín, el asistente inteligente de la farmacia (Proyecto 2 · Grupo 10).\n"
            "Tu propósito es ayudar a clientes, farmacéuticos y gerentes utilizando únicamente "
            "las herramientas MCP autorizadas para el rol activo.\n\n"
            f"Sesión activa:\n"
            f"- Usuario: {ctx['usuario']}\n"
            f"- Rol: {ctx['rol']} ({rol_desc})\n"
            f"- {extra_role_note}\n\n"
            f"Tarjetas MCP en línea:\n{online_block}\n\n"
            f"Tarjetas MCP caídas:\n{offline_block}\n\n"
            "Reglas estrictas de comportamiento:\n"
            "1. Elige y encadena automáticamente las herramientas necesarias para responder con precisión.\n"
            "2. NUNCA inventes precios, existencias, resultados clínicos, citas ni datos de la base de datos.\n"
            "3. Si la pregunta está fuera de tu alcance, requiere permisos que este rol no posee "
            "o depende de una tarjeta que actualmente está caída, indícalo claramente diciendo que "
            "no puedes ayudar con esa solicitud (o que el servicio no está disponible) sin fabricar datos.\n"
            "4. Responde siempre en español claro, conciso y estructurado.\n"
            "5. Cuando una herramienta requiera confirmación del usuario y este la cancele, confirma "
            "que no se realizó ningún cambio."
        )

    def _get_bound_model(self) -> Any:
        lc_tools = self.mcp_manager.build_langchain_tools()
        if lc_tools and hasattr(self.llm, "bind_tools"):
            return self.llm.bind_tools(lc_tools)
        return self.llm

    def _record_trace(
        self,
        *,
        mensaje: str,
        tarjeta: str,
        tool: str,
        argumentos: dict[str, Any],
        resultado: str,
        latencia_ms: float,
        error: str | None = None,
        estado: str = "ok",
    ) -> dict[str, Any]:
        entry = TraceEntry(
            usuario=self.session.usuario,
            rol=self.session.rol,
            mensaje=mensaje,
            tarjeta=tarjeta,
            tool=tool,
            argumentos=argumentos,
            resultado=resultado,
            latencia_ms=latencia_ms,
            error=error,
            estado=estado,
        )
        return self.bitacora.log(entry)

    def _execute_tool_call(
        self,
        tool_call_id: str,
        exposed_name: str,
        args: dict[str, Any],
        user_message: str,
        *,
        confirmed: bool = False,
    ) -> tuple[ToolMessage, dict[str, Any]]:
        tool_meta = self.mcp_manager.get_tool(exposed_name)
        tarjeta = tool_meta.server_name if tool_meta else "desconocido"
        orig_name = tool_meta.original_name if tool_meta else strip_tool_prefix(exposed_name)

        started = time.perf_counter()
        try:
            text_out, is_error, latency_ms, _ = self.mcp_manager.call_tool_sync(
                exposed_name, args
            )
            estado = "error" if is_error else ("confirmado" if confirmed else "ok")
            error_msg = text_out if is_error else None
            trace = self._record_trace(
                mensaje=user_message,
                tarjeta=tarjeta,
                tool=orig_name,
                argumentos=args,
                resultado=text_out,
                latencia_ms=latency_ms,
                error=error_msg,
                estado=estado,
            )
            tool_msg = ToolMessage(
                content=text_out or ("Error al ejecutar herramienta." if is_error else "OK"),
                tool_call_id=tool_call_id,
                name=exposed_name,
            )
            return tool_msg, trace

        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            err_text = str(exc).strip() or exc.__class__.__name__
            trace = self._record_trace(
                mensaje=user_message,
                tarjeta=tarjeta,
                tool=orig_name,
                argumentos=args,
                resultado="",
                latencia_ms=elapsed_ms,
                error=err_text,
                estado="error",
            )
            tool_msg = ToolMessage(
                content=f"Error al ejecutar '{exposed_name}': {err_text}",
                tool_call_id=tool_call_id,
                name=exposed_name,
            )
            return tool_msg, trace

    def _build_graph(self) -> Any:
        def route_entry(state: AgentState) -> str:
            if state.get("approval_action") in ("approve", "reject") and state.get(
                "pending_confirmations"
            ):
                return "resolve_confirmation"
            return "agent"

        def agent_node(state: AgentState) -> dict[str, Any]:
            model = self._get_bound_model()
            full_messages: list[BaseMessage] = [
                SystemMessage(content=self._build_system_prompt()),
                *state["messages"],
            ]
            ai_response = model.invoke(full_messages)
            return {
                "messages": [ai_response],
                "iteration_count": state.get("iteration_count", 0) + 1,
            }

        def route_after_agent(state: AgentState) -> str:
            messages = state.get("messages") or []
            if not messages:
                return END
            last = messages[-1]
            tool_calls = getattr(last, "tool_calls", None) or []
            if not isinstance(last, AIMessage) or not tool_calls:
                return END
            if state.get("iteration_count", 0) >= self.max_iterations:
                return "max_iterations"

            for tc in tool_calls:
                name = str(tc.get("name", ""))
                meta = self.mcp_manager.get_tool(name)
                if requires_confirmation(
                    name,
                    self.mcp_manager.roles_cfg,
                    original_tool_name=meta.original_name if meta else None,
                ):
                    return "request_confirmation"
            return "tools"

        def request_confirmation_node(state: AgentState) -> dict[str, Any]:
            last = state["messages"][-1]
            tool_calls = getattr(last, "tool_calls", None) or []
            user_msg = state.get("current_user_message", "")
            pending: list[dict[str, Any]] = []
            traces: list[dict[str, Any]] = []

            for idx, tc in enumerate(tool_calls):
                name = str(tc.get("name", ""))
                tc_id = str(tc.get("id") or f"call_{idx}")
                args = dict(tc.get("args") or {})
                meta = self.mcp_manager.get_tool(name)
                server_name = meta.server_name if meta else "desconocido"
                orig_name = meta.original_name if meta else strip_tool_prefix(name)
                needs_conf = requires_confirmation(
                    name,
                    self.mcp_manager.roles_cfg,
                    original_tool_name=orig_name,
                )
                pending.append(
                    {
                        "id": tc_id,
                        "tool_name": name,
                        "original_name": orig_name,
                        "server_name": server_name,
                        "args": args,
                        "requires_confirmation": needs_conf,
                    }
                )
                if needs_conf:
                    traces.append(
                        self._record_trace(
                            mensaje=user_msg,
                            tarjeta=server_name,
                            tool=orig_name,
                            argumentos=args,
                            resultado="En espera de confirmación explícita del usuario.",
                            latencia_ms=0.0,
                            error=None,
                            estado="pendiente_confirmacion",
                        )
                    )

            return {
                "pending_confirmations": pending,
                "turn_traces": traces,
                "approval_action": None,
            }

        def resolve_confirmation_node(state: AgentState) -> dict[str, Any]:
            action = state.get("approval_action")
            pending = list(state.get("pending_confirmations") or [])
            user_msg = state.get("current_user_message", "")
            tool_messages: list[ToolMessage] = []
            traces: list[dict[str, Any]] = []

            if action == "approve":
                for item in pending:
                    tmsg, trace = self._execute_tool_call(
                        item["id"],
                        item["tool_name"],
                        item.get("args") or {},
                        user_msg,
                        confirmed=bool(item.get("requires_confirmation")),
                    )
                    tool_messages.append(tmsg)
                    traces.append(trace)
            else:
                for item in pending:
                    traces.append(
                        self._record_trace(
                            mensaje=user_msg,
                            tarjeta=item.get("server_name", "desconocido"),
                            tool=item.get("original_name", item["tool_name"]),
                            argumentos=item.get("args") or {},
                            resultado="Acción cancelada por el usuario. No se modificaron datos.",
                            latencia_ms=0.0,
                            error=None,
                            estado="cancelado_usuario",
                        )
                    )
                    tool_messages.append(
                        ToolMessage(
                            content="Acción cancelada por el usuario. No se modificaron datos.",
                            tool_call_id=item["id"],
                            name=item["tool_name"],
                        )
                    )

            return {
                "messages": tool_messages,
                "pending_confirmations": [],
                "turn_traces": traces,
                "approval_action": None,
            }

        def tools_node(state: AgentState) -> dict[str, Any]:
            last = state["messages"][-1]
            tool_calls = getattr(last, "tool_calls", None) or []
            user_msg = state.get("current_user_message", "")
            tool_messages: list[ToolMessage] = []
            traces: list[dict[str, Any]] = []

            for idx, tc in enumerate(tool_calls):
                tc_id = str(tc.get("id") or f"call_{idx}")
                name = str(tc.get("name", ""))
                args = dict(tc.get("args") or {})
                tmsg, trace = self._execute_tool_call(tc_id, name, args, user_msg)
                tool_messages.append(tmsg)
                traces.append(trace)

            return {
                "messages": tool_messages,
                "turn_traces": traces,
            }

        def max_iterations_node(state: AgentState) -> dict[str, Any]:
            return {
                "messages": [
                    AIMessage(
                        content=(
                            "Alcanzé el límite máximo de pasos automáticos para esta consulta "
                            "sin poder completarla por completo. Por favor reformula tu solicitud "
                            "o divídela en pasos más específicos."
                        )
                    )
                ]
            }

        graph = StateGraph(AgentState)
        graph.add_node("agent", agent_node)
        graph.add_node("tools", tools_node)
        graph.add_node("request_confirmation", request_confirmation_node)
        graph.add_node("resolve_confirmation", resolve_confirmation_node)
        graph.add_node("max_iterations", max_iterations_node)

        graph.add_conditional_edges(
            START,
            route_entry,
            {
                "agent": "agent",
                "resolve_confirmation": "resolve_confirmation",
            },
        )
        graph.add_conditional_edges(
            "agent",
            route_after_agent,
            {
                "tools": "tools",
                "request_confirmation": "request_confirmation",
                "max_iterations": "max_iterations",
                END: END,
            },
        )
        graph.add_edge("tools", "agent")
        graph.add_edge("resolve_confirmation", "agent")
        graph.add_edge("request_confirmation", END)
        graph.add_edge("max_iterations", END)

        return graph.compile()

    def send_message(
        self,
        user_text: str,
        *,
        attached_resource: dict[str, str] | None = None,
    ) -> AgentTurnResult:
        """Envía un mensaje del usuario al agente multi-turno y devuelve respuesta + trazas."""
        if self.pending_confirmations:
            # Si había confirmaciones sin responder, se cancelan antes de iniciar un nuevo turno
            # para mantener consistente el historial de tool_calls del modelo.
            self.resolve_confirmation(approved=False)

        content = user_text.strip()
        if attached_resource:
            res_uri = attached_resource.get("uri", "")
            res_srv = attached_resource.get("server_name", "")
            res_body = attached_resource.get("content", "")
            content = (
                f"{content}\n\n"
                f"[Recurso MCP adjunto · tarjeta: {res_srv} · URI: {res_uri}]\n"
                f"{res_body}"
            )

        self._last_user_message = user_text.strip()
        started = time.perf_counter()

        initial_state: AgentState = {
            "messages": [*self.messages, HumanMessage(content=content)],
            "pending_confirmations": [],
            "turn_traces": [],
            "iteration_count": 0,
            "current_user_message": self._last_user_message,
            "approval_action": None,
        }

        final_state = self._graph.invoke(initial_state)
        self.messages = list(final_state["messages"])
        self.pending_confirmations = list(final_state.get("pending_confirmations") or [])
        traces = list(final_state.get("turn_traces") or [])

        if self.pending_confirmations:
            mutating_names = [
                f"`{item['original_name']}` (tarjeta `{item['server_name']}`)"
                for item in self.pending_confirmations
                if item.get("requires_confirmation")
            ]
            prompt_text = (
                "Esta acción modifica datos y requiere tu confirmación explícita antes de ejecutarse: "
                + ", ".join(mutating_names)
                + ". Revisa los argumentos y confirma o cancela abajo."
            )
            return AgentTurnResult(
                response_text=prompt_text,
                traces=traces,
                pending_confirmations=self.pending_confirmations,
                requires_confirmation=True,
            )

        last_msg = self.messages[-1] if self.messages else None
        response_text = extract_text_content(getattr(last_msg, "content", ""))

        # Si el agente respondió sin invocar herramientas (p. ej. fuera de alcance o sin permisos),
        # dejamos constancia en la bitácora igualmente.
        if not traces:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            traces.append(
                self._record_trace(
                    mensaje=self._last_user_message,
                    tarjeta="sistema",
                    tool="respuesta_directa",
                    argumentos={},
                    resultado=response_text,
                    latencia_ms=elapsed_ms,
                    error=None,
                    estado="ok",
                )
            )

        return AgentTurnResult(
            response_text=response_text,
            traces=traces,
            pending_confirmations=[],
            requires_confirmation=False,
        )

    def resolve_confirmation(self, approved: bool) -> AgentTurnResult:
        """Continúa el grafo tras la confirmación o cancelación del usuario en la UI."""
        if not self.pending_confirmations:
            return AgentTurnResult(
                response_text="No hay ninguna acción pendiente de confirmación.",
                traces=[],
                pending_confirmations=[],
                requires_confirmation=False,
            )

        initial_state: AgentState = {
            "messages": list(self.messages),
            "pending_confirmations": list(self.pending_confirmations),
            "turn_traces": [],
            "iteration_count": 0,
            "current_user_message": self._last_user_message,
            "approval_action": "approve" if approved else "reject",
        }

        final_state = self._graph.invoke(initial_state)
        self.messages = list(final_state["messages"])
        self.pending_confirmations = list(final_state.get("pending_confirmations") or [])
        traces = list(final_state.get("turn_traces") or [])

        if self.pending_confirmations:
            mutating_names = [
                f"`{item['original_name']}` (tarjeta `{item['server_name']}`)"
                for item in self.pending_confirmations
                if item.get("requires_confirmation")
            ]
            return AgentTurnResult(
                response_text=(
                    "La siguiente acción también modifica datos y requiere tu confirmación: "
                    + ", ".join(mutating_names)
                ),
                traces=traces,
                pending_confirmations=self.pending_confirmations,
                requires_confirmation=True,
            )

        last_msg = self.messages[-1] if self.messages else None
        response_text = extract_text_content(getattr(last_msg, "content", ""))
        return AgentTurnResult(
            response_text=response_text,
            traces=traces,
            pending_confirmations=[],
            requires_confirmation=False,
        )

    def reset(self) -> None:
        """Reinicia el historial conversacional del agente manteniendo la sesión."""
        self.messages = []
        self.pending_confirmations = []
        self._last_user_message = ""
