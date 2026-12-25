"""In-process execution manager for explicitly approved local model tasks."""

from __future__ import annotations

import asyncio
from app.providers import ollama, openai_compatible
from app.tasks.service import fail_task, finish_task, get_task
from app.tasks.context import build_task_prompt

_ACTIVE: dict[str, asyncio.Task[None]] = {}


def _adapter(provider: str):
    if provider == "ollama":
        return ollama
    if provider == "openai_compatible":
        return openai_compatible
    raise ValueError("Unsupported local provider.")


async def _execute(task_id: str, provider: str, model: str) -> None:
    try:
        task = get_task(task_id)
        adapter = _adapter(provider)
        response = await adapter.generate(model, build_task_prompt(task["prompt"], task["project_id"]))
        finish_task(
            task_id,
            response["response"],
            provider=provider,
            model=model,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        fail_task(task_id, str(exc)[:1000])
    finally:
        current = asyncio.current_task()
        if _ACTIVE.get(task_id) is current:
            _ACTIVE.pop(task_id, None)


def launch_task(task_id: str, provider: str, model: str) -> None:
    """Schedule a task on the current runtime event loop."""
    current = _ACTIVE.get(task_id)
    if current is not None and not current.done():
        raise RuntimeError("This task is already executing.")
    job = asyncio.create_task(_execute(task_id, provider, model))
    _ACTIVE[task_id] = job


def cancel_execution(task_id: str) -> bool:
    """Cancel an in-flight local inference request when it is still active."""
    job = _ACTIVE.get(task_id)
    if job is None or job.done():
        return False
    job.cancel()
    return True
