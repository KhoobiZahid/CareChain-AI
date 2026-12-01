"""Optional LLM adapter (Ollama or any OpenAI-compatible endpoint).

Default provider is 'none': the app is fully functional without an LLM, using
deterministic retrieval/templates. When enabled, the LLM is only allowed to
rephrase/summarise structured, already-extracted content; its output is always
labelled AI-generated. Not exercised by the automated tests (no model/key here).
"""
from __future__ import annotations

import httpx

from ..config import get_settings


def available() -> bool:
    return get_settings().llm_provider in ("ollama", "openai_compat")


def complete(system: str, user: str, timeout: float = 60.0) -> str:
    s = get_settings()
    if s.llm_provider == "ollama":
        r = httpx.post(f"{s.llm_base_url}/api/chat", timeout=timeout, json={
            "model": s.llm_model, "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["message"]["content"]
    if s.llm_provider == "openai_compat":
        r = httpx.post(f"{s.llm_base_url}/v1/chat/completions", timeout=timeout,
                       headers={"Authorization": f"Bearer {s.llm_api_key}"} if s.llm_api_key else {},
                       json={"model": s.llm_model, "temperature": 0.1,
                             "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    raise RuntimeError("LLM provider not configured")
