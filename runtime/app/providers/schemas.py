"""Ollama provider request and response models."""

from pydantic import BaseModel, Field


class OllamaChatRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=20_000)


class OllamaModel(BaseModel):
    name: str
    size: int | None = None
    modified_at: str | None = None


class OllamaModelsResponse(BaseModel):
    provider: str
    models: list[OllamaModel]


class OllamaChatResponse(BaseModel):
    provider: str
    model: str
    response: str
    done: bool
    total_duration: int | None = None
