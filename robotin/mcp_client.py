"""Cliente MCP dinámico y tolerante a fallos sobre Streamable HTTP (`/mcp`).

Características:
- Lee `robotin/servers.yaml` (expandiendo `${VAR:-default}`) y `robotin/roles.yaml`.
- Según el rol de la sesión, solo se conecta a las tarjetas permitidas enviando
  `Authorization: Bearer <token>` (y `Origin` opcional si `MCP_ORIGIN` está definido).
- Descubre dinámicamente `tools/list`, `resources/list`, `resources/templates/list` y `prompts/list`.
- Filtra estrictamente las herramientas según `roles.yaml` (Capa 1) y agrega prefijo
  `<tarjeta>__<tool>` automáticamente cuando hay colisión de nombres.
- Tolerante a fallos: reporta `en línea` / `caído` por cada tarjeta permitida y sigue
  operando con los servidores sanos si uno o más no responden.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import re
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, create_model

from robotin.auth import UserSession
from robotin.config import (
    get_allowed_servers,
    load_env,
    load_roles_config,
    load_servers_config,
    requires_confirmation,
)

_URI_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


@dataclass
class ServerStatus:
    """Estado de disponibilidad de una tarjeta MCP permitida para el rol."""

    name: str
    url: str
    descripcion: str
    estado: str  # "en línea" | "caído"
    error: str | None = None
    latencia_ms: float = 0.0
    tools_count: int = 0
    resources_count: int = 0
    templates_count: int = 0
    prompts_count: int = 0


@dataclass
class DiscoveredTool:
    """Herramienta MCP descubierta en tiempo de ejecución y filtrada por rol."""

    server_name: str
    original_name: str
    exposed_name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = False


@dataclass
class DiscoveredResource:
    """Recurso MCP estático descubierto vía `resources/list`."""

    server_name: str
    uri: str
    name: str
    description: str = ""
    mime_type: str | None = None


@dataclass
class DiscoveredResourceTemplate:
    """Plantilla de recurso MCP descubierta vía `resources/templates/list`."""

    server_name: str
    uri_template: str
    name: str
    description: str = ""
    mime_type: str | None = None
    parameters: list[str] = field(default_factory=list)


@dataclass
class DiscoveredPrompt:
    """Prompt MCP descubierto vía `prompts/list`."""

    server_name: str
    name: str
    description: str = ""
    arguments: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class DiscoveryResult:
    """Resultado consolidado del descubrimiento MCP para la sesión activa."""

    statuses: list[ServerStatus]
    tools: list[DiscoveredTool]
    resources: list[DiscoveredResource]
    resource_templates: list[DiscoveredResourceTemplate]
    prompts: list[DiscoveredPrompt]


def extract_uri_template_params(uri_template: str) -> list[str]:
    """Extrae los nombres de parámetros `{param}` en orden sin duplicados."""
    seen: set[str] = set()
    params: list[str] = []
    for match in _URI_PARAM_RE.finditer(uri_template):
        name = match.group(1)
        if name not in seen:
            seen.add(name)
            params.append(name)
    return params


def render_uri_template(uri_template: str, values: Mapping[str, Any]) -> str:
    """Sustituye los parámetros `{param}` de una plantilla de recurso MCP."""
    missing: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        val = values.get(key)
        if val is None or str(val).strip() == "":
            missing.append(key)
            return match.group(0)
        return quote(str(val).strip(), safe="-_.~")

    rendered = _URI_PARAM_RE.sub(_sub, uri_template)
    if missing:
        raise ValueError(f"Faltan parámetros requeridos para el recurso: {', '.join(missing)}")
    return rendered


def build_auth_headers(token: str, origin: str | None = None) -> dict[str, str]:
    """Construye los encabezados HTTP de seguridad para Streamable HTTP."""
    headers = {"Authorization": f"Bearer {token}"}
    resolved_origin = origin if origin is not None else os.environ.get("MCP_ORIGIN", "").strip()
    if resolved_origin:
        headers["Origin"] = resolved_origin
    return headers


def resolve_tool_collisions(tools: list[DiscoveredTool]) -> list[DiscoveredTool]:
    """Agrega prefijo `<tarjeta>__` únicamente a herramientas con nombres en colisión."""
    counts = Counter(t.original_name for t in tools)
    resolved: list[DiscoveredTool] = []
    for tool in tools:
        exposed = (
            f"{tool.server_name}__{tool.original_name}"
            if counts[tool.original_name] > 1
            else tool.original_name
        )
        resolved.append(
            DiscoveredTool(
                server_name=tool.server_name,
                original_name=tool.original_name,
                exposed_name=exposed,
                description=tool.description,
                input_schema=tool.input_schema,
                requires_confirmation=tool.requires_confirmation,
            )
        )
    return resolved


def _item_to_text(item: Any) -> str:
    """Convierte un bloque de contenido MCP en texto legible."""
    if item is None:
        return ""
    if isinstance(item, str):
        return item
    if hasattr(item, "text") and getattr(item, "text") is not None:
        return str(item.text)
    if hasattr(item, "resource") and getattr(item, "resource") is not None:
        res = item.resource
        if hasattr(res, "text") and res.text is not None:
            return str(res.text)
        if hasattr(res, "uri"):
            return f"[Recurso embebido: {res.uri}]"
    if hasattr(item, "data") and hasattr(item, "mimeType"):
        return f"[Contenido binario {item.mimeType} ({len(str(item.data))} bytes codificados)]"
    if isinstance(item, dict):
        if "text" in item and item["text"] is not None:
            return str(item["text"])
        return json.dumps(item, ensure_ascii=False, default=str)
    if hasattr(item, "model_dump"):
        return json.dumps(item.model_dump(), ensure_ascii=False, default=str)
    return str(item)


def format_tool_result(result: Any) -> tuple[str, bool]:
    """Formatea un `CallToolResult` de MCP en `(texto, is_error)`."""
    if result is None:
        return "", False
    is_error = bool(getattr(result, "isError", False))
    parts: list[str] = []

    content = getattr(result, "content", None)
    if isinstance(content, list):
        for block in content:
            text = _item_to_text(block)
            if text:
                parts.append(text)
    elif content is not None:
        parts.append(_item_to_text(content))

    structured = getattr(result, "structuredContent", None)
    if structured is not None and not parts:
        parts.append(json.dumps(structured, ensure_ascii=False, default=str))

    return "\n".join(parts).strip(), is_error


def format_resource_result(result: Any) -> str:
    """Formatea un `ReadResourceResult` de MCP en texto."""
    if result is None:
        return ""
    contents = getattr(result, "contents", None)
    if not contents:
        return str(result)
    parts: list[str] = []
    for item in contents:
        if hasattr(item, "text") and item.text is not None:
            parts.append(str(item.text))
        elif hasattr(item, "blob") and item.blob is not None:
            mime = getattr(item, "mimeType", "application/octet-stream")
            parts.append(f"[Contenido binario {mime}: {len(str(item.blob))} chars base64]")
        else:
            parts.append(_item_to_text(item))
    return "\n\n".join(parts).strip()


def format_prompt_result(result: Any) -> str:
    """Formatea un `GetPromptResult` de MCP en un mensaje consolidado para el agente."""
    if result is None:
        return ""
    messages = getattr(result, "messages", None) or []
    parts: list[str] = []
    for msg in messages:
        content = getattr(msg, "content", None)
        text = _item_to_text(content)
        if text:
            parts.append(text)
    if not parts and getattr(result, "description", None):
        return str(result.description)
    return "\n\n".join(parts).strip()


def _json_schema_type_to_python(prop_schema: dict[str, Any]) -> Any:
    """Traduce tipos básicos de JSON Schema a anotaciones de Python para Pydantic."""
    schema_type = prop_schema.get("type")
    if isinstance(schema_type, list):
        non_null = [t for t in schema_type if t != "null"]
        schema_type = non_null[0] if non_null else "string"

    if schema_type == "integer":
        return int
    if schema_type == "number":
        return float
    if schema_type == "boolean":
        return bool
    if schema_type == "array":
        items = prop_schema.get("items")
        if isinstance(items, dict):
            return list[_json_schema_type_to_python(items)]  # type: ignore[valid-type]
        return list[Any]
    if schema_type == "object":
        return dict[str, Any]
    return str


def _build_args_model(tool_name: str, input_schema: dict[str, Any]) -> type[BaseModel]:
    """Crea dinámicamente un modelo Pydantic desde el `inputSchema` JSON Schema de una tool MCP."""
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    required_set = set(input_schema.get("required") or []) if isinstance(input_schema, dict) else set()

    fields: dict[str, Any] = {}
    if isinstance(properties, dict):
        for prop_name, raw_prop in properties.items():
            if not isinstance(raw_prop, dict):
                raw_prop = {}
            py_type = _json_schema_type_to_python(raw_prop)
            desc = str(raw_prop.get("description", "") or "")
            if prop_name in required_set:
                fields[prop_name] = (py_type, Field(..., description=desc))
            else:
                default_val = raw_prop.get("default", None)
                fields[prop_name] = (py_type | None, Field(default=default_val, description=desc))

    safe_model_name = re.sub(r"[^A-Za-z0-9_]", "_", f"Args_{tool_name}")
    return create_model(safe_model_name, **fields)


@asynccontextmanager
async def default_streamable_http_session(
    url: str,
    headers: dict[str, str],
    timeout_seconds: float,
) -> AsyncIterator[Any]:
    """Abre una sesión MCP por transporte Streamable HTTP (`/mcp`) con JWT."""
    from mcp import ClientSession
    import mcp.client.streamable_http as streamable_mod

    if hasattr(streamable_mod, "streamable_http_client"):
        async with httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds, read=max(timeout_seconds, 30.0)),
            follow_redirects=True,
        ) as http_client:
            async with streamable_mod.streamable_http_client(
                url,
                http_client=http_client,
            ) as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    yield session
    else:
        async with streamable_mod.streamablehttp_client(
            url,
            headers=headers,
            timeout=timedelta(seconds=timeout_seconds),
            sse_read_timeout=timedelta(seconds=max(timeout_seconds, 30.0)),
        ) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                yield session


def run_async(coro: Any) -> Any:
    """Ejecuta una corrutina de forma segura desde código síncrono (p. ej. Streamlit)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class MCPClientManager:
    """Gestor de clientes MCP filtrado por rol, con descubrimiento dinámico y tolerancia a fallos."""

    def __init__(
        self,
        session: UserSession,
        *,
        roles_cfg: dict[str, Any] | None = None,
        servers_cfg: dict[str, dict[str, str]] | None = None,
        timeout_seconds: float | None = None,
        origin: str | None = None,
        session_factory: Callable[[str, dict[str, str], float], Any] | None = None,
    ) -> None:
        load_env()
        self.session = session
        self.roles_cfg = load_roles_config() if roles_cfg is None else roles_cfg
        self.servers_cfg = load_servers_config() if servers_cfg is None else servers_cfg
        self.allowed_map: dict[str, list[str]] = get_allowed_servers(session.rol, self.roles_cfg)

        if timeout_seconds is None:
            raw_timeout = os.environ.get("MCP_TIMEOUT_SECONDS", "8").strip()
            try:
                self.timeout_seconds = max(1.0, float(raw_timeout))
            except ValueError:
                self.timeout_seconds = 8.0
        else:
            self.timeout_seconds = float(timeout_seconds)

        self.origin = origin
        self._session_factory = session_factory or default_streamable_http_session

        self.statuses: dict[str, ServerStatus] = {}
        self.tools: dict[str, DiscoveredTool] = {}
        self.resources: list[DiscoveredResource] = []
        self.resource_templates: list[DiscoveredResourceTemplate] = []
        self.prompts: list[DiscoveredPrompt] = []

    def get_allowed_server_configs(self) -> dict[str, dict[str, str]]:
        """Devuelve únicamente las tarjetas autorizadas para el rol actual."""
        return {
            name: self.servers_cfg[name]
            for name in self.allowed_map
            if name in self.servers_cfg
        }

    def _headers(self) -> dict[str, str]:
        return build_auth_headers(self.session.token, origin=self.origin)

    async def _discover_single_server(
        self,
        server_name: str,
        server_cfg: dict[str, str],
    ) -> tuple[
        ServerStatus,
        list[DiscoveredTool],
        list[DiscoveredResource],
        list[DiscoveredResourceTemplate],
        list[DiscoveredPrompt],
    ]:
        url = server_cfg.get("url", "")
        descripcion = server_cfg.get("descripcion", server_name)
        allowed_tools = set(self.allowed_map.get(server_name, []))
        started = time.perf_counter()

        try:
            async def _probe() -> tuple[
                list[DiscoveredTool],
                list[DiscoveredResource],
                list[DiscoveredResourceTemplate],
                list[DiscoveredPrompt],
            ]:
                async with self._session_factory(
                    url, self._headers(), self.timeout_seconds
                ) as mcp_session:
                    await mcp_session.initialize()

                    # 1. Tools (obligatorio, filtrado estrictamente por roles.yaml)
                    found_tools: list[DiscoveredTool] = []
                    try:
                        tools_resp = await mcp_session.list_tools()
                        raw_tools = getattr(tools_resp, "tools", None) or []
                        for t in raw_tools:
                            orig_name = str(getattr(t, "name", "")).strip()
                            if not orig_name or orig_name not in allowed_tools:
                                continue
                            schema = getattr(t, "inputSchema", None) or {}
                            if not isinstance(schema, dict):
                                schema = {}
                            found_tools.append(
                                DiscoveredTool(
                                    server_name=server_name,
                                    original_name=orig_name,
                                    exposed_name=orig_name,
                                    description=str(getattr(t, "description", "") or "").strip(),
                                    input_schema=schema,
                                    requires_confirmation=requires_confirmation(
                                        orig_name,
                                        self.roles_cfg,
                                        original_tool_name=orig_name,
                                    ),
                                )
                            )
                    except Exception:
                        pass

                    # 2. Resources estáticos (tolerante si el servidor no expone resources)
                    found_resources: list[DiscoveredResource] = []
                    if hasattr(mcp_session, "list_resources"):
                        try:
                            res_resp = await mcp_session.list_resources()
                            for r in getattr(res_resp, "resources", None) or []:
                                found_resources.append(
                                    DiscoveredResource(
                                        server_name=server_name,
                                        uri=str(getattr(r, "uri", "")),
                                        name=str(getattr(r, "name", "") or getattr(r, "uri", "")),
                                        description=str(getattr(r, "description", "") or "").strip(),
                                        mime_type=getattr(r, "mimeType", None),
                                    )
                                )
                        except Exception:
                            pass

                    # 3. Resource templates (`{id}`, etc.)
                    found_templates: list[DiscoveredResourceTemplate] = []
                    if hasattr(mcp_session, "list_resource_templates"):
                        try:
                            tpl_resp = await mcp_session.list_resource_templates()
                            for tpl in getattr(tpl_resp, "resourceTemplates", None) or []:
                                uri_tpl = str(getattr(tpl, "uriTemplate", ""))
                                if not uri_tpl:
                                    continue
                                found_templates.append(
                                    DiscoveredResourceTemplate(
                                        server_name=server_name,
                                        uri_template=uri_tpl,
                                        name=str(getattr(tpl, "name", "") or uri_tpl),
                                        description=str(getattr(tpl, "description", "") or "").strip(),
                                        mime_type=getattr(tpl, "mimeType", None),
                                        parameters=extract_uri_template_params(uri_tpl),
                                    )
                                )
                        except Exception:
                            pass

                    # 4. Prompts
                    found_prompts: list[DiscoveredPrompt] = []
                    if hasattr(mcp_session, "list_prompts"):
                        try:
                            prompts_resp = await mcp_session.list_prompts()
                            for p in getattr(prompts_resp, "prompts", None) or []:
                                args_list: list[dict[str, Any]] = []
                                for arg in getattr(p, "arguments", None) or []:
                                    args_list.append(
                                        {
                                            "name": str(getattr(arg, "name", "")),
                                            "description": str(
                                                getattr(arg, "description", "") or ""
                                            ).strip(),
                                            "required": bool(getattr(arg, "required", False)),
                                        }
                                    )
                                found_prompts.append(
                                    DiscoveredPrompt(
                                        server_name=server_name,
                                        name=str(getattr(p, "name", "")),
                                        description=str(getattr(p, "description", "") or "").strip(),
                                        arguments=args_list,
                                    )
                                )
                        except Exception:
                            pass

                    return found_tools, found_resources, found_templates, found_prompts

            tools, resources, templates, prompts = await asyncio.wait_for(
                _probe(),
                timeout=self.timeout_seconds + 2.0,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            status = ServerStatus(
                name=server_name,
                url=url,
                descripcion=descripcion,
                estado="en línea",
                error=None,
                latencia_ms=round(elapsed_ms, 2),
                tools_count=len(tools),
                resources_count=len(resources),
                templates_count=len(templates),
                prompts_count=len(prompts),
            )
            return status, tools, resources, templates, prompts

        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            msg = str(exc).strip() or exc.__class__.__name__
            status = ServerStatus(
                name=server_name,
                url=url,
                descripcion=descripcion,
                estado="caído",
                error=msg,
                latencia_ms=round(elapsed_ms, 2),
            )
            return status, [], [], [], []

    async def discover(self) -> DiscoveryResult:
        """Descubre herramientas, recursos y prompts de todas las tarjetas permitidas en paralelo."""
        allowed_servers = self.get_allowed_server_configs()
        tasks = [
            self._discover_single_server(name, cfg)
            for name, cfg in allowed_servers.items()
        ]
        results = await asyncio.gather(*tasks, return_exceptions=False) if tasks else []

        statuses: list[ServerStatus] = []
        raw_tools: list[DiscoveredTool] = []
        all_resources: list[DiscoveredResource] = []
        all_templates: list[DiscoveredResourceTemplate] = []
        all_prompts: list[DiscoveredPrompt] = []

        for status, tools, resources, templates, prompts in results:
            statuses.append(status)
            raw_tools.extend(tools)
            all_resources.extend(resources)
            all_templates.extend(templates)
            all_prompts.extend(prompts)

        resolved_tools = resolve_tool_collisions(raw_tools)

        self.statuses = {s.name: s for s in statuses}
        self.tools = {t.exposed_name: t for t in resolved_tools}
        self.resources = all_resources
        self.resource_templates = all_templates
        self.prompts = all_prompts

        return DiscoveryResult(
            statuses=statuses,
            tools=resolved_tools,
            resources=all_resources,
            resource_templates=all_templates,
            prompts=all_prompts,
        )

    def discover_sync(self) -> DiscoveryResult:
        return run_async(self.discover())

    def get_tool(self, exposed_name: str) -> DiscoveredTool | None:
        return self.tools.get(exposed_name)

    async def call_tool(
        self,
        exposed_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> tuple[str, bool, float, DiscoveredTool]:
        """Invoca una herramienta permitida en su servidor MCP correspondiente."""
        tool = self.tools.get(exposed_name)
        if tool is None:
            raise PermissionError(
                f"La herramienta '{exposed_name}' no está disponible o no está permitida "
                f"para el rol '{self.session.rol}'."
            )

        server_cfg = self.servers_cfg.get(tool.server_name)
        if not server_cfg:
            raise RuntimeError(f"Servidor '{tool.server_name}' no configurado en servers.yaml.")

        started = time.perf_counter()
        async with self._session_factory(
            server_cfg["url"],
            self._headers(),
            self.timeout_seconds,
        ) as mcp_session:
            await mcp_session.initialize()
            raw_result = await asyncio.wait_for(
                mcp_session.call_tool(tool.original_name, arguments or {}),
                timeout=max(self.timeout_seconds * 2.0, 20.0),
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        text, is_error = format_tool_result(raw_result)
        return text, is_error, round(elapsed_ms, 2), tool

    def call_tool_sync(
        self,
        exposed_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> tuple[str, bool, float, DiscoveredTool]:
        return run_async(self.call_tool(exposed_name, arguments))

    async def read_resource(self, server_name: str, uri: str) -> tuple[str, float]:
        """Lee un recurso MCP en una tarjeta autorizada para el rol."""
        if server_name not in self.allowed_map:
            raise PermissionError(
                f"El rol '{self.session.rol}' no tiene acceso al servidor '{server_name}'."
            )
        server_cfg = self.servers_cfg.get(server_name)
        if not server_cfg:
            raise RuntimeError(f"Servidor '{server_name}' no encontrado en servers.yaml.")

        started = time.perf_counter()
        async with self._session_factory(
            server_cfg["url"],
            self._headers(),
            self.timeout_seconds,
        ) as mcp_session:
            await mcp_session.initialize()
            result = await asyncio.wait_for(
                mcp_session.read_resource(uri),
                timeout=max(self.timeout_seconds * 2.0, 15.0),
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return format_resource_result(result), round(elapsed_ms, 2)

    def read_resource_sync(self, server_name: str, uri: str) -> tuple[str, float]:
        return run_async(self.read_resource(server_name, uri))

    async def get_prompt(
        self,
        server_name: str,
        prompt_name: str,
        arguments: dict[str, str] | None = None,
    ) -> tuple[str, float]:
        """Obtiene un prompt MCP expandido desde una tarjeta autorizada."""
        if server_name not in self.allowed_map:
            raise PermissionError(
                f"El rol '{self.session.rol}' no tiene acceso al servidor '{server_name}'."
            )
        server_cfg = self.servers_cfg.get(server_name)
        if not server_cfg:
            raise RuntimeError(f"Servidor '{server_name}' no encontrado en servers.yaml.")

        clean_args = {
            k: str(v) for k, v in (arguments or {}).items() if v is not None and str(v) != ""
        }
        started = time.perf_counter()
        async with self._session_factory(
            server_cfg["url"],
            self._headers(),
            self.timeout_seconds,
        ) as mcp_session:
            await mcp_session.initialize()
            result = await asyncio.wait_for(
                mcp_session.get_prompt(prompt_name, clean_args or None),
                timeout=max(self.timeout_seconds * 2.0, 15.0),
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return format_prompt_result(result), round(elapsed_ms, 2)

    def get_prompt_sync(
        self,
        server_name: str,
        prompt_name: str,
        arguments: dict[str, str] | None = None,
    ) -> tuple[str, float]:
        return run_async(self.get_prompt(server_name, prompt_name, arguments))

    def build_langchain_tools(self) -> list[StructuredTool]:
        """Construye objetos `StructuredTool` de LangChain con el esquema exacto para `bind_tools`."""
        lc_tools: list[StructuredTool] = []
        for tool in self.tools.values():
            args_model = _build_args_model(tool.exposed_name, tool.input_schema)

            def _make_runner(tool_exposed_name: str) -> Callable[..., str]:
                def _run(**kwargs: Any) -> str:
                    text, _, _, _ = self.call_tool_sync(tool_exposed_name, kwargs)
                    return text

                return _run

            desc = tool.description or f"Herramienta '{tool.original_name}' de la tarjeta '{tool.server_name}'."
            if tool.requires_confirmation:
                desc = f"{desc} [Acción que modifica datos: requiere confirmación explícita del usuario]."

            lc_tools.append(
                StructuredTool.from_function(
                    func=_make_runner(tool.exposed_name),
                    name=tool.exposed_name,
                    description=desc,
                    args_schema=args_model,
                )
            )
        return lc_tools
