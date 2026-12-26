"""Static catalog of supported AI provider adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Classification = Literal["local", "free", "free_tier", "paid", "unknown"]
AdapterKind = Literal["ollama", "openai_compatible", "anthropic", "gemini"]


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    name: str
    classification: Classification
    adapter: AdapterKind
    default_base_url: str
    requires_api_key: bool
    description: str
    docs_url: str
    fixed_base_url: bool = True
    default_models: tuple[str, ...] = ()


PROVIDER_SPECS: dict[str, ProviderSpec] = {
    "openrouter": ProviderSpec(
        id="openrouter",
        name="OpenRouter",
        classification="free_tier",
        adapter="openai_compatible",
        default_base_url="https://openrouter.ai/api/v1",
        requires_api_key=True,
        description="OpenAI-compatible gateway with free and paid models. Free-tier limits and paid models require explicit opt-in.",
        docs_url="https://openrouter.ai/docs",
    ),
    "openai": ProviderSpec(
        id="openai",
        name="OpenAI",
        classification="paid",
        adapter="openai_compatible",
        default_base_url="https://api.openai.com/v1",
        requires_api_key=True,
        description="Hosted OpenAI models. Usage is billed by OpenAI and requires paid opt-in.",
        docs_url="https://platform.openai.com/docs",
    ),
    "gemini": ProviderSpec(
        id="gemini",
        name="Google Gemini",
        classification="free_tier",
        adapter="gemini",
        default_base_url="https://generativelanguage.googleapis.com",
        requires_api_key=True,
        description="Google Gemini API. Has a free tier and paid usage; requires explicit opt-in.",
        docs_url="https://ai.google.dev/gemini-api/docs",
    ),
    "anthropic": ProviderSpec(
        id="anthropic",
        name="Anthropic Claude",
        classification="paid",
        adapter="anthropic",
        default_base_url="https://api.anthropic.com",
        requires_api_key=True,
        description="Hosted Claude models. Usage is billed by Anthropic and requires paid opt-in.",
        docs_url="https://docs.anthropic.com",
    ),
    "deepseek": ProviderSpec(
        id="deepseek",
        name="DeepSeek",
        classification="paid",
        adapter="openai_compatible",
        default_base_url="https://api.deepseek.com/v1",
        requires_api_key=True,
        description="DeepSeek hosted API. Usage is billed by DeepSeek and requires paid opt-in.",
        docs_url="https://api-docs.deepseek.com",
    ),
    "groq": ProviderSpec(
        id="groq",
        name="Groq",
        classification="free_tier",
        adapter="openai_compatible",
        default_base_url="https://api.groq.com/openai/v1",
        requires_api_key=True,
        description="Groq hosted inference with free-tier limits. Requires explicit opt-in.",
        docs_url="https://console.groq.com/docs",
    ),
    "ollama": ProviderSpec(
        id="ollama",
        name="Ollama",
        classification="local",
        adapter="ollama",
        default_base_url="http://127.0.0.1:11434",
        requires_api_key=False,
        description="Local Ollama runtime. No API key and no third-party charges.",
        docs_url="https://ollama.com",
        fixed_base_url=False,
    ),
    "lm_studio": ProviderSpec(
        id="lm_studio",
        name="LM Studio",
        classification="local",
        adapter="openai_compatible",
        default_base_url="http://127.0.0.1:1234/v1",
        requires_api_key=False,
        description="Local LM Studio server with an OpenAI-compatible API.",
        docs_url="https://lmstudio.ai/docs",
        fixed_base_url=False,
    ),
    "openai_compatible": ProviderSpec(
        id="openai_compatible",
        name="Custom OpenAI-compatible endpoint",
        classification="unknown",
        adapter="openai_compatible",
        default_base_url="http://127.0.0.1:8000/v1",
        requires_api_key=False,
        description="Any OpenAI-compatible endpoint. Local addresses are classified local; remote addresses require HTTPS, a key, and paid opt-in.",
        docs_url="",
        fixed_base_url=False,
    ),
}

PROVIDER_ORDER: tuple[str, ...] = tuple(PROVIDER_SPECS.keys())

PAID_OPT_IN_CLASSIFICATIONS: frozenset[str] = frozenset({"paid", "free_tier", "unknown"})
