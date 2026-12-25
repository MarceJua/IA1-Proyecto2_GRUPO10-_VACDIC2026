"""Proveedor de LLM configurable únicamente por `.env` (`LLM_PROVIDER=gemini | groq | ollama`)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from robotin.config import load_env

SUPPORTED_PROVIDERS = frozenset({"gemini", "ollama", "groq"})


class LLMConfigError(RuntimeError):
    """Error de configuración del modelo de lenguaje."""


@dataclass(frozen=True)
class LLMInfo:
    """Metadatos del proveedor y modelo activo (sin incluir API keys)."""

    provider: str
    model: str
    base_url: str | None = None

    @property
    def label(self) -> str:
        if self.provider == "ollama" and self.base_url:
            return f"ollama · {self.model} ({self.base_url})"
        return f"{self.provider} · {self.model}"


def get_llm_config(env: Mapping[str, str] | None = None) -> LLMInfo:
    """Lee la configuración del LLM desde variables de entorno sin exponer secretos."""
    if env is None:
        load_env()
        source: Mapping[str, str] = os.environ
    else:
        source = env

    provider = source.get("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise LLMConfigError(
            f"LLM_PROVIDER={provider!r} no soportado. Use uno de: gemini, groq, ollama."
        )

    if provider == "gemini":
        model = source.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
        return LLMInfo(provider="gemini", model=model)

    if provider == "ollama":
        model = source.get("OLLAMA_MODEL", "qwen2.5:7b").strip() or "qwen2.5:7b"
        base_url = (
            source.get("OLLAMA_BASE_URL", "http://localhost:11434").strip()
            or "http://localhost:11434"
        )
        return LLMInfo(provider="ollama", model=model, base_url=base_url)

    model = (
        source.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
        or "llama-3.3-70b-versatile"
    )
    return LLMInfo(provider="groq", model=model)


def create_llm(
    env: Mapping[str, str] | None = None,
    *,
    temperature: float = 0.0,
) -> Any:
    """Instancia el modelo LangChain correspondiente a `LLM_PROVIDER` sin cambiar código."""
    if env is None:
        load_env()
        source: Mapping[str, str] = os.environ
    else:
        source = env

    info = get_llm_config(source)

    if info.provider == "gemini":
        api_key = source.get("GEMINI_API_KEY", "").strip()
        if not api_key or api_key == "tu_api_key_aqui":
            raise LLMConfigError(
                "Falta configurar GEMINI_API_KEY en el archivo .env para usar LLM_PROVIDER=gemini."
            )
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=info.model,
            google_api_key=api_key,
            temperature=temperature,
        )

    if info.provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=info.model,
            base_url=info.base_url,
            temperature=temperature,
        )

    if info.provider == "groq":
        api_key = source.get("GROQ_API_KEY", "").strip()
        if not api_key:
            raise LLMConfigError(
                "Falta configurar GROQ_API_KEY en el archivo .env para usar LLM_PROVIDER=groq."
            )
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=info.model,
            api_key=api_key,
            temperature=temperature,
        )

    raise LLMConfigError(f"Proveedor de LLM no soportado: {info.provider!r}")
