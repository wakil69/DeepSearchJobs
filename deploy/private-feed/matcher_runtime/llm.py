"""Deployment overlay for the upstream Matcher: local inference only."""
import asyncio
from http.client import HTTPConnection
import json
import os
import re

from pydantic import BaseModel

MAX_BODY = 2 * 1024 * 1024
MAX_PROMPT = 48000
HOST = "matcher-model"
PORT = 11434
MODEL_NAME = re.compile(r"[A-Za-z0-9._:/-]{1,80}\Z")


class LLMConfig(BaseModel):
    provider: str = "ollama"
    model: str = ""
    api_key: str = ""
    api_base: str | None = None


def resolve_api_key(stored, provider):
    # This runtime will never use external API credentials.
    return ""


def get_llm_config():
    model = os.environ.get("MATCHER_LOCAL_MODEL", "")
    if not MODEL_NAME.fullmatch(model):
        raise ValueError("The private inference model is not configured")
    return LLMConfig(model=model)


def local_chat(prompt, system_prompt, config, cap, temperature, *, json_mode=False):
    allowed = get_llm_config()
    if config is not None and (config.provider != "ollama" or config.model != allowed.model
                               or config.api_key or config.api_base):
        raise ValueError("Only the configured private inference model is permitted")
    if (not isinstance(prompt, str) or (system_prompt is not None and not isinstance(system_prompt, str))
            or len(prompt) + len(system_prompt or "") > MAX_PROMPT):
        raise ValueError("Resume or job description is too long for private inference")
    messages = ([{"role": "system", "content": system_prompt}] if system_prompt else [])
    messages.append({"role": "user", "content": prompt})
    payload = {"model": allowed.model, "messages": messages, "stream": False,
               "options": {"num_ctx": 8192, "num_predict": min(max(int(cap), 1), 4096),
                           "temperature": min(max(float(temperature), 0), 1)}}
    if json_mode:
        payload["format"] = "json"
    conn = HTTPConnection(HOST, PORT, timeout=120)
    try:
        conn.request("POST", "/api/chat", json.dumps(payload).encode(),
                     {"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read(MAX_BODY + 1)
        if resp.status != 200 or len(raw) > MAX_BODY:
            raise ValueError("Private inference could not complete this request")
        data = json.loads(raw)
        if data.get("done_reason") == "length":
            raise ValueError("Private inference reached its output limit")
        text = data.get("message", {}).get("content", "")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Private inference returned no text")
        return text.strip()
    except (OSError, ValueError, AttributeError, TypeError):
        raise ValueError("Private inference could not complete this request") from None
    finally:
        conn.close()


async def complete(prompt, system_prompt=None, config=None, max_tokens=4096, temperature=0.7):
    return await asyncio.to_thread(local_chat, prompt, system_prompt, config, max_tokens, temperature)


async def complete_json(prompt, system_prompt=None, config=None, max_tokens=4096, retries=2):
    system = (system_prompt or "") + "\nReturn exactly one JSON object, without Markdown."
    for attempt in range(min(max(int(retries), 0), 1) + 1):
        text = await asyncio.to_thread(local_chat, prompt, system, config, max_tokens,
                                       0 if attempt == 0 else 0.15, json_mode=True)
        try:
            result = json.loads(text)
            if isinstance(result, dict):
                return result
        except json.JSONDecodeError:
            pass
    raise ValueError("Private inference did not return valid JSON")


async def check_llm_health(config=None, *, include_details=False, test_prompt=None):
    try:
        local = get_llm_config()
        text = await complete("Reply with OK.", config=config, max_tokens=8, temperature=0)
        return {"healthy": bool(text), "provider": "ollama", "model": local.model}
    except ValueError:
        return {"healthy": False, "provider": "ollama", "error_code": "private_model_unavailable"}
