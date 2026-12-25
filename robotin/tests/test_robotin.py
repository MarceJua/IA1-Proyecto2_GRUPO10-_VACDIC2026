"""Pruebas unitarias de Robotín (HU-10) sin llamadas a LLMs reales ni servidores activos.

Verifica:
1. Firma y validación JWT HS256 compatible con los servidores del repositorio.
2. Autenticación bcrypt contra `farmacia.usuario_app` (simulada) sin exponer tokens al LLM.
3. Filtrado estricto por rol en `robotin/roles.yaml` y resolución de colisiones de tools.
4. Expansión de `robotin/servers.yaml` con `${VAR:-default}`.
5. Detección de herramientas que modifican datos y flujo de confirmación en LangGraph.
6. Tolerancia a fallos ante servidores caídos, más descubrimiento de recursos y prompts.
7. Configuración de proveedor LLM por variables de entorno.
8. Escritura segura en bitácora JSONL (`bitacora.jsonl`) con redacción de secretos.
"""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import bcrypt
import jwt
import pytest
from langchain_core.messages import AIMessage

from robotin.agent import RobotinAgent
from robotin.auth import (
    AuthenticationError,
    UserSession,
    authenticate_user,
    create_jwt_token,
    decode_jwt_token,
    verify_password,
)
from robotin.config import (
    expand_env_vars,
    get_allowed_servers,
    get_mutating_tools,
    load_roles_config,
    load_servers_config,
    requires_confirmation,
)
from robotin.llm import LLMConfigError, create_llm, get_llm_config
from robotin.logger import BitacoraLogger, TraceEntry
from robotin.mcp_client import (
    DiscoveredTool,
    MCPClientManager,
    extract_uri_template_params,
    render_uri_template,
    resolve_tool_collisions,
)


# ---------------------------------------------------------------------------
# Helpers de simulación (DB, servidores MCP y LLM determinista)
# ---------------------------------------------------------------------------


class FakeCursor:
    def __init__(self, users: dict[str, tuple[Any, ...]]) -> None:
        self._users = users
        self._result: tuple[Any, ...] | None = None

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute(self, query: str, params: tuple[Any, ...] | None = None) -> None:
        assert "farmacia.usuario_app" in query
        username = params[0] if params else ""
        self._result = self._users.get(username)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._result


class FakeConnection:
    def __init__(self, users: dict[str, tuple[Any, ...]]) -> None:
        self._users = users

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return FakeCursor(self._users)


class FakeMCPSession:
    """Simula un `mcp.ClientSession` con tools, resources, templates y prompts."""

    def __init__(
        self,
        *,
        tools: list[dict[str, Any]] | None = None,
        resources: list[dict[str, Any]] | None = None,
        templates: list[dict[str, Any]] | None = None,
        prompts: list[dict[str, Any]] | None = None,
        tool_handler: Any = None,
    ) -> None:
        self._tools = tools or []
        self._resources = resources or []
        self._templates = templates or []
        self._prompts = prompts or []
        self._tool_handler = tool_handler
        self.called_tools: list[tuple[str, dict[str, Any]]] = []

    async def initialize(self) -> Any:
        return SimpleNamespace(capabilities=SimpleNamespace(tools={}, resources={}, prompts={}))

    async def list_tools(self) -> Any:
        return SimpleNamespace(
            tools=[
                SimpleNamespace(
                    name=t["name"],
                    description=t.get("description", ""),
                    inputSchema=t.get("inputSchema", {"type": "object", "properties": {}}),
                )
                for t in self._tools
            ]
        )

    async def list_resources(self) -> Any:
        return SimpleNamespace(
            resources=[
                SimpleNamespace(
                    uri=r["uri"],
                    name=r.get("name", r["uri"]),
                    description=r.get("description", ""),
                    mimeType=r.get("mimeType", "application/json"),
                )
                for r in self._resources
            ]
        )

    async def list_resource_templates(self) -> Any:
        return SimpleNamespace(
            resourceTemplates=[
                SimpleNamespace(
                    uriTemplate=t["uriTemplate"],
                    name=t.get("name", t["uriTemplate"]),
                    description=t.get("description", ""),
                    mimeType=t.get("mimeType", "application/json"),
                )
                for t in self._templates
            ]
        )

    async def list_prompts(self) -> Any:
        return SimpleNamespace(
            prompts=[
                SimpleNamespace(
                    name=p["name"],
                    description=p.get("description", ""),
                    arguments=[
                        SimpleNamespace(
                            name=a["name"],
                            description=a.get("description", ""),
                            required=a.get("required", False),
                        )
                        for a in p.get("arguments", [])
                    ],
                )
                for p in self._prompts
            ]
        )

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.called_tools.append((name, arguments))
        if self._tool_handler:
            text = self._tool_handler(name, arguments)
        else:
            text = json.dumps({"tool": name, "args": arguments, "ok": True}, ensure_ascii=False)
        return SimpleNamespace(content=[SimpleNamespace(text=text)], isError=False)

    async def read_resource(self, uri: str) -> Any:
        return SimpleNamespace(
            contents=[SimpleNamespace(text=f'{{"uri": "{uri}", "contenido": "ok"}}')]
        )

    async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> Any:
        return SimpleNamespace(
            description=f"Prompt {name}",
            messages=[
                SimpleNamespace(
                    role="user",
                    content=SimpleNamespace(
                        text=f"Ejecuta análisis '{name}' con {json.dumps(arguments or {}, sort_keys=True)}"
                    ),
                )
            ],
        )


class FakeLLM:
    """Modelo determinista en memoria que registra los mensajes recibidos y retorna respuestas."""

    def __init__(self, responses: list[AIMessage]) -> None:
        self._responses = list(responses)
        self.invocations: list[list[Any]] = []
        self.bound_tools: list[Any] = []

    def bind_tools(self, tools: list[Any]) -> FakeLLM:
        self.bound_tools = list(tools)
        return self

    def invoke(self, messages: list[Any]) -> AIMessage:
        self.invocations.append(list(messages))
        if not self._responses:
            return AIMessage(content="Sin más respuestas configuradas.")
        return self._responses.pop(0)


def _make_session(
    *,
    usuario: str = "cliente15",
    rol: str = "cliente",
    cliente_id: int | None = 15,
    sucursal_id: int | None = None,
    secret: str = "secreto_pruebas_grupo10_32_bytes_minimo",
) -> UserSession:
    token, exp = create_jwt_token(
        usuario=usuario,
        rol=rol,
        cliente_id=cliente_id,
        sucursal_id=sucursal_id,
        secret=secret,
        expire_minutes=30,
    )
    return UserSession(
        usuario_id=1,
        usuario=usuario,
        rol=rol,
        cliente_id=cliente_id,
        sucursal_id=sucursal_id,
        token=token,
        exp=exp,
    )


# ---------------------------------------------------------------------------
# 1. Pruebas de JWT y Autenticación (compatibilidad con servidores del equipo)
# ---------------------------------------------------------------------------


def test_jwt_payload_and_hs256_signature_compatible_with_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "secreto_compartido_equipo_10_32bytes_ok"
    now = int(time.time())
    token, exp = create_jwt_token(
        usuario="farm.zona1",
        rol="farmaceutico",
        cliente_id=None,
        sucursal_id=1,
        secret=secret,
        expire_minutes=45,
        now=now,
    )

    header = jwt.get_unverified_header(token)
    assert header["alg"] == "HS256"

    claims = decode_jwt_token(token, secret=secret)
    assert claims["sub"] == "farm.zona1"
    assert isinstance(claims["sub"], str)
    assert claims["rol"] == "farmaceutico"
    assert claims["cliente_id"] is None
    assert claims["sucursal_id"] == 1
    assert claims["exp"] == exp == now + (45 * 60)

    # Compatibilidad directa con la función de validación del Servidor 1 (Medicina)
    monkeypatch.setenv("JWT_SECRET", secret)
    from servidores.medicina.auth import validar_token

    srv_claims, srv_err = validar_token(f"Bearer {token}")
    assert srv_err is None
    assert srv_claims is not None
    assert srv_claims["sub"] == "farm.zona1"
    assert srv_claims["rol"] == "farmaceutico"
    assert srv_claims["sucursal_id"] == 1


def test_jwt_rejects_bad_secret_expired_or_invalid_role() -> None:
    secret_a = "secreto_A_pruebas_hs256_al_menos_32bytes"
    secret_b = "secreto_B_pruebas_hs256_al_menos_32bytes"
    token, _ = create_jwt_token(
        usuario="cliente15",
        rol="cliente",
        cliente_id=15,
        secret=secret_a,
        expire_minutes=15,
    )
    with pytest.raises(jwt.InvalidSignatureError):
        decode_jwt_token(token, secret=secret_b)

    expired_token, _ = create_jwt_token(
        usuario="gerente",
        rol="gerente",
        secret=secret_a,
        expire_minutes=1,
        now=int(time.time()) - 3600,
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_jwt_token(expired_token, secret=secret_a)

    with pytest.raises(ValueError, match="Rol no permitido"):
        create_jwt_token(usuario="x", rol="admin", secret=secret_a)

    with pytest.raises(ValueError, match="cliente_id"):
        create_jwt_token(usuario="cliente99", rol="cliente", cliente_id=None, secret=secret_a)


def test_authenticate_user_bcrypt_and_public_context_hides_token() -> None:
    pw_hash = bcrypt.hashpw(b"clave_super_segura", bcrypt.gensalt(rounds=4)).decode("utf-8")
    fake_users = {
        "cliente15": (4, "cliente15", pw_hash, "cliente", 15, None),
    }

    assert verify_password("clave_super_segura", pw_hash) is True
    assert verify_password("incorrecta", pw_hash) is False

    session = authenticate_user(
        "cliente15",
        "clave_super_segura",
        db_url="postgresql://robotin_auth:pass@localhost:5433/farmacia",
        secret="secreto_test_10_al_menos_32_bytes_seguro",
        expire_minutes=30,
        connection_factory=lambda _dsn: FakeConnection(fake_users),
    )
    assert session.usuario == "cliente15"
    assert session.rol == "cliente"
    assert session.cliente_id == 15
    assert session.sucursal_id is None
    assert "token" not in session.public_context()

    with pytest.raises(AuthenticationError):
        authenticate_user(
            "cliente15",
            "wrong_pass",
            db_url="postgresql://robotin_auth:pass@localhost:5433/farmacia",
            secret="secreto_test_10_al_menos_32_bytes_seguro",
            connection_factory=lambda _dsn: FakeConnection(fake_users),
        )

    with pytest.raises(AuthenticationError):
        authenticate_user(
            "no_existe",
            "clave_super_segura",
            db_url="postgresql://robotin_auth:pass@localhost:5433/farmacia",
            secret="secreto_test_10_al_menos_32_bytes_seguro",
            connection_factory=lambda _dsn: FakeConnection(fake_users),
        )


# ---------------------------------------------------------------------------
# 2. Pruebas de filtrado estricto por rol (`roles.yaml`) y colisiones
# ---------------------------------------------------------------------------


def test_roles_yaml_strict_matrix() -> None:
    cfg = load_roles_config()

    cliente = get_allowed_servers("cliente", cfg)
    assert "medicina" not in cliente
    assert set(cliente.keys()) == {"soporte", "base_datos", "citas", "marketing"}
    assert "reindexar_catalogo" not in cliente["soporte"]
    assert "explicar_consulta" not in cliente["base_datos"]
    assert cliente["marketing"] == ["productos_relacionados"]
    assert "registrar_asistencia" not in cliente["citas"]

    farma = get_allowed_servers("farmaceutico", cfg)
    assert "medicina" in farma
    assert "diagnosticar" in farma["medicina"]
    assert "reindexar_catalogo" not in farma["soporte"]
    assert "explicar_consulta" not in farma["base_datos"]
    assert "registrar_asistencia" in farma["citas"]
    assert "proponer_campana" not in farma["marketing"]

    gerente = get_allowed_servers("gerente", cfg)
    assert set(gerente.keys()) == {"medicina", "soporte", "marketing", "base_datos", "citas"}
    assert "reindexar_catalogo" in gerente["soporte"]
    assert "explicar_consulta" in gerente["base_datos"]
    assert "evaluar_k" in gerente["marketing"]
    assert "agendar_cita" not in gerente["citas"]

    assert get_allowed_servers("rol_inventado", cfg) == {}


def test_mcp_client_strict_role_filtering_and_auth_header() -> None:
    session = _make_session(usuario="cliente15", rol="cliente", cliente_id=15)
    connected_urls: list[str] = []
    seen_headers: list[dict[str, str]] = []

    fake_by_port = {
        ":8002/": FakeMCPSession(
            tools=[
                {"name": "buscar_producto", "description": "Busca productos"},
                {"name": "reindexar_catalogo", "description": "Solo gerente (debe filtrarse)"},
            ]
        ),
        ":8003/": FakeMCPSession(
            tools=[
                {"name": "productos_relacionados", "description": "Productos relacionados"},
                {"name": "evaluar_k", "description": "Solo gerente (debe filtrarse)"},
            ]
        ),
        ":8004/": FakeMCPSession(
            tools=[
                {"name": "listar_vistas", "description": "Lista vistas"},
                {"name": "explicar_consulta", "description": "Solo gerente (debe filtrarse)"},
            ]
        ),
        ":8005/": FakeMCPSession(
            tools=[
                {"name": "mis_citas", "description": "Mis citas"},
                {"name": "registrar_asistencia", "description": "Solo farmacéutico (debe filtrarse)"},
            ]
        ),
    }

    @asynccontextmanager
    async def fake_factory(url: str, headers: dict[str, str], _timeout: float):
        connected_urls.append(url)
        seen_headers.append(headers)
        for port_key, srv in fake_by_port.items():
            if port_key in url:
                yield srv
                return
        raise AssertionError(f"El rol cliente no debía conectarse a {url}")

    manager = MCPClientManager(session, session_factory=fake_factory)
    result = manager.discover_sync()

    # Nunca debe tocar Medicina (:8001)
    assert all(":8001/" not in u for u in connected_urls)
    assert all(h["Authorization"] == f"Bearer {session.token}" for h in seen_headers)

    exposed_names = {t.exposed_name for t in result.tools}
    assert exposed_names == {
        "buscar_producto",
        "productos_relacionados",
        "listar_vistas",
        "mis_citas",
    }
    assert "reindexar_catalogo" not in exposed_names
    assert "evaluar_k" not in exposed_names
    assert "explicar_consulta" not in exposed_names
    assert "registrar_asistencia" not in exposed_names

    with pytest.raises(PermissionError):
        manager.call_tool_sync("reindexar_catalogo", {})


def test_tool_name_collision_adds_card_prefix() -> None:
    tools = [
        DiscoveredTool("soporte", "consultar", "consultar", "Soporte"),
        DiscoveredTool("base_datos", "consultar", "consultar", "BD"),
        DiscoveredTool("citas", "mis_citas", "mis_citas", "Citas"),
    ]
    resolved = resolve_tool_collisions(tools)
    by_server = {(t.server_name, t.original_name): t.exposed_name for t in resolved}

    assert by_server[("soporte", "consultar")] == "soporte__consultar"
    assert by_server[("base_datos", "consultar")] == "base_datos__consultar"
    assert by_server[("citas", "mis_citas")] == "mis_citas"


# ---------------------------------------------------------------------------
# 3. Pruebas de expansión de `servers.yaml`
# ---------------------------------------------------------------------------


def test_servers_yaml_expansion_defaults_and_tailscale_ips() -> None:
    assert expand_env_vars("http://${FOO:-localhost}:8001/mcp", env={}) == "http://localhost:8001/mcp"
    assert expand_env_vars("http://${FOO:-localhost}:8001/mcp", env={"FOO": ""}) == "http://localhost:8001/mcp"
    assert expand_env_vars("http://${FOO:-localhost}:8001/mcp", env={"FOO": "100.64.1.2"}) == "http://100.64.1.2:8001/mcp"

    default_cfg = load_servers_config(env={})
    assert set(default_cfg.keys()) == {"medicina", "soporte", "marketing", "base_datos", "citas"}
    assert default_cfg["medicina"]["url"] == "http://localhost:8001/mcp"
    assert default_cfg["soporte"]["url"] == "http://localhost:8002/mcp"
    assert default_cfg["marketing"]["url"] == "http://localhost:8003/mcp"
    assert default_cfg["base_datos"]["url"] == "http://localhost:8004/mcp"
    assert default_cfg["citas"]["url"] == "http://localhost:8005/mcp"
    assert all(s["transport"] == "streamable_http" for s in default_cfg.values())

    ts_cfg = load_servers_config(
        env={
            "TAILSCALE_INT1_IP": "100.80.10.1",
            "TAILSCALE_INT2_IP": "100.80.10.2",
            "TAILSCALE_INT3_IP": "100.80.10.3",
        }
    )
    assert ts_cfg["medicina"]["url"] == "http://100.80.10.1:8001/mcp"
    assert ts_cfg["soporte"]["url"] == "http://100.80.10.1:8002/mcp"
    assert ts_cfg["marketing"]["url"] == "http://100.80.10.2:8003/mcp"
    assert ts_cfg["base_datos"]["url"] == "http://100.80.10.2:8004/mcp"
    assert ts_cfg["citas"]["url"] == "http://100.80.10.3:8005/mcp"


# ---------------------------------------------------------------------------
# 4. Detección de confirmación obligatoria y flujo del agente LangGraph
# ---------------------------------------------------------------------------


def test_requires_confirmation_detection() -> None:
    cfg = load_roles_config()
    mutating = get_mutating_tools(cfg)
    assert mutating == frozenset(
        {"reindexar_catalogo", "agendar_cita", "cancelar_cita", "registrar_asistencia"}
    )

    for tool_name in mutating:
        assert requires_confirmation(tool_name, cfg) is True
        assert requires_confirmation(f"citas__{tool_name}", cfg) is True

    for ro_tool in ("buscar_producto", "consultar", "diagnosticar", "mis_citas", "evaluar_k"):
        assert requires_confirmation(ro_tool, cfg) is False


def test_agent_chaining_confirmation_and_no_jwt_leak(tmp_path: Path) -> None:
    session = _make_session(usuario="cliente15", rol="cliente", cliente_id=15)
    citas_srv = FakeMCPSession(
        tools=[
            {
                "name": "consultar_disponibilidad",
                "description": "Consulta disponibilidad",
                "inputSchema": {
                    "type": "object",
                    "properties": {"servicio": {"type": "string"}, "fecha": {"type": "string"}},
                },
            },
            {
                "name": "agendar_cita",
                "description": "Agenda una cita",
                "inputSchema": {
                    "type": "object",
                    "properties": {"servicio": {"type": "string"}, "fecha": {"type": "string"}},
                },
            },
            {
                "name": "cancelar_cita",
                "description": "Cancela una cita",
                "inputSchema": {"type": "object", "properties": {"cita_id": {"type": "integer"}}},
            },
        ]
    )

    @asynccontextmanager
    async def fake_factory(url: str, _headers: dict[str, str], _timeout: float):
        if ":8005/" in url:
            yield citas_srv
        else:
            yield FakeMCPSession(tools=[])

    manager = MCPClientManager(session, session_factory=fake_factory)
    manager.discover_sync()
    bitacora = BitacoraLogger(tmp_path / "bitacora.jsonl")

    # Flujo 1: consulta de lectura -> encadenamiento hacia agendar_cita (debe pausar)
    fake_llm = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "consultar_disponibilidad",
                        "args": {"servicio": "Vacunación", "fecha": "2026-12-28"},
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_2",
                        "name": "agendar_cita",
                        "args": {"servicio": "Vacunación", "fecha": "2026-12-28T09:00"},
                    }
                ],
            ),
            AIMessage(content="¡Listo! Tu cita de vacunación fue agendada para el 2026-12-28."),
        ]
    )

    agent = RobotinAgent(session, fake_llm, manager, bitacora=bitacora)
    turn1 = agent.send_message("Agenda una cita de vacunación el 28 de diciembre")

    # Debe haber ejecutado consultar_disponibilidad, pero PAUSADO antes de agendar_cita
    assert turn1.requires_confirmation is True
    assert len(turn1.pending_confirmations) == 1
    assert turn1.pending_confirmations[0]["original_name"] == "agendar_cita"
    assert [name for name, _ in citas_srv.called_tools] == ["consultar_disponibilidad"]

    # Verifica que el JWT NUNCA apareció en ningún mensaje enviado al LLM
    for inv in fake_llm.invocations:
        for msg in inv:
            assert session.token not in str(getattr(msg, "content", ""))

    # Al confirmar, ahora sí ejecuta agendar_cita y devuelve la respuesta final
    turn2 = agent.resolve_confirmation(approved=True)
    assert turn2.requires_confirmation is False
    assert "agendada" in turn2.response_text
    assert [name for name, _ in citas_srv.called_tools] == [
        "consultar_disponibilidad",
        "agendar_cita",
    ]

    # Flujo 2: si el usuario CANCELA cancelar_cita, NO se ejecuta en el servidor MCP
    fake_llm2 = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[{"id": "call_3", "name": "cancelar_cita", "args": {"cita_id": 42}}],
            ),
            AIMessage(content="Entendido, no se canceló la cita #42."),
        ]
    )
    citas_srv.called_tools.clear()
    agent2 = RobotinAgent(session, fake_llm2, manager, bitacora=bitacora)
    t_pause = agent2.send_message("Cancela mi cita 42")
    assert t_pause.requires_confirmation is True
    assert citas_srv.called_tools == []

    t_cancel = agent2.resolve_confirmation(approved=False)
    assert t_cancel.requires_confirmation is False
    assert citas_srv.called_tools == []
    assert "no se canceló" in t_cancel.response_text.lower()

    entries = bitacora.read_recent(limit=20)
    estados = [e["estado"] for e in entries]
    assert "pendiente_confirmacion" in estados
    assert "confirmado" in estados
    assert "cancelado_usuario" in estados


# ---------------------------------------------------------------------------
# 5. Tolerancia a fallos ante servidor caído + recursos y prompts
# ---------------------------------------------------------------------------


def test_fault_tolerance_and_resources_templates_prompts() -> None:
    session = _make_session(usuario="gerente", rol="gerente", cliente_id=None, sucursal_id=None)

    soporte_srv = FakeMCPSession(
        tools=[{"name": "buscar_producto", "description": "Busca productos"}],
        resources=[
            {
                "uri": "farmacia://politicas/devoluciones",
                "name": "Política de devoluciones",
                "description": "Reglas oficiales",
            }
        ],
        templates=[
            {
                "uriTemplate": "farmacia://producto/{id}",
                "name": "Ficha de producto",
                "description": "Detalle por ID",
            }
        ],
        prompts=[
            {
                "name": "resumen_producto",
                "description": "Genera ficha comercial",
                "arguments": [{"name": "producto", "required": True}],
            }
        ],
    )

    @asynccontextmanager
    async def flaky_factory(url: str, _headers: dict[str, str], _timeout: float):
        if ":8001/" in url:
            raise ConnectionRefusedError("Medicina no responde en :8001")
        if ":8003/" in url:
            raise TimeoutError("Marketing excedió tiempo de espera")
        if ":8002/" in url:
            yield soporte_srv
            return
        yield FakeMCPSession(tools=[{"name": "listar_vistas"}, {"name": "agenda_sucursal"}])

    manager = MCPClientManager(session, session_factory=flaky_factory, timeout_seconds=2.0)
    discovery = manager.discover_sync()

    status_map = {s.name: s for s in discovery.statuses}
    assert status_map["medicina"].estado == "caído"
    assert "8001" in (status_map["medicina"].error or "")
    assert status_map["marketing"].estado == "caído"
    assert status_map["soporte"].estado == "en línea"
    assert status_map["base_datos"].estado == "en línea"
    assert status_map["citas"].estado == "en línea"

    # Las tools, recursos, plantillas y prompts de los servidores sanos siguen funcionando
    assert "buscar_producto" in manager.tools
    assert len(manager.resources) == 1
    assert len(manager.resource_templates) == 1
    assert manager.resource_templates[0].parameters == ["id"]
    assert extract_uri_template_params("farmacia://sucursal/{sucursal_id}/prod/{id}") == [
        "sucursal_id",
        "id",
    ]
    assert render_uri_template("farmacia://producto/{id}", {"id": "42"}) == "farmacia://producto/42"

    res_text, _ = manager.read_resource_sync("soporte", "farmacia://producto/42")
    assert "farmacia://producto/42" in res_text

    prompt_text, _ = manager.get_prompt_sync("soporte", "resumen_producto", {"producto": "Ibuprofeno"})
    assert "Ibuprofeno" in prompt_text


# ---------------------------------------------------------------------------
# 6. Proveedor LLM configurable por `.env`
# ---------------------------------------------------------------------------


def test_llm_provider_selection_from_env() -> None:
    g = get_llm_config({"LLM_PROVIDER": "gemini", "GEMINI_MODEL": "gemini-2.5-flash"})
    assert g.provider == "gemini"
    assert g.model == "gemini-2.5-flash"

    o = get_llm_config(
        {
            "LLM_PROVIDER": "ollama",
            "OLLAMA_BASE_URL": "http://localhost:11434",
            "OLLAMA_MODEL": "qwen2.5:7b",
        }
    )
    assert o.provider == "ollama"
    assert o.model == "qwen2.5:7b"
    assert "qwen2.5:7b" in o.label

    q = get_llm_config({"LLM_PROVIDER": "groq", "GROQ_MODEL": "llama-3.3-70b-versatile"})
    assert q.provider == "groq"

    with pytest.raises(LLMConfigError):
        get_llm_config({"LLM_PROVIDER": "proveedor_desconocido"})

    with pytest.raises(LLMConfigError, match="GEMINI_API_KEY"):
        create_llm({"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": ""})

    with pytest.raises(LLMConfigError, match="GROQ_API_KEY"):
        create_llm({"LLM_PROVIDER": "groq", "GROQ_API_KEY": ""})


# ---------------------------------------------------------------------------
# 7. Bitácora JSONL y redacción de secretos
# ---------------------------------------------------------------------------


def test_bitacora_jsonl_writes_entries_and_redacts_secrets(tmp_path: Path) -> None:
    log_file = tmp_path / "bitacora.jsonl"
    logger = BitacoraLogger(log_file)

    record = logger.log(
        TraceEntry(
            usuario="farm.zona1",
            rol="farmaceutico",
            mensaje="Verificar existencias de ibuprofeno",
            tarjeta="medicina",
            tool="revisar_existencias",
            argumentos={
                "producto": "Ibuprofeno",
                "authorization": "Bearer eyJ_secreto_no_guardar",
                "jwt_token": "super_secreto",
            },
            resultado='{"existencias": 45}',
            latencia_ms=123.456,
            error=None,
            estado="ok",
        )
    )

    assert log_file.is_file()
    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])

    assert parsed["usuario"] == "farm.zona1"
    assert parsed["rol"] == "farmaceutico"
    assert parsed["tarjeta"] == "medicina"
    assert parsed["tool"] == "revisar_existencias"
    assert parsed["latencia_ms"] == 123.46
    assert parsed["timestamp"]
    assert parsed["argumentos"]["producto"] == "Ibuprofeno"
    assert parsed["argumentos"]["authorization"] == "[REDACTED]"
    assert parsed["argumentos"]["jwt_token"] == "[REDACTED]"
    assert record["argumentos"]["jwt_token"] == "[REDACTED]"
