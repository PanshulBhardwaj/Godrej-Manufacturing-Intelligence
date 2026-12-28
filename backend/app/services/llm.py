"""The only place that talks to a language model. Returns validated, typed objects or raises LLMError; never invents a reply.

* Providers: Anthropic Messages API, or any OpenAI-compatible /chat/completions server (OpenAI, Gemini, Ollama, LM Studio...).
* Only the structured JSON answer is read. Any private reasoning a provider returns is ignored and never stored or shown.
* `Reply.model` and the token counts come from the provider's response, so a run can only be labelled AI if a model answered.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

from ..config import get_settings

log = logging.getLogger("godrej_mi")
URLS = {"anthropic": "https://api.anthropic.com", "openai": "https://api.openai.com/v1", "gemini": "https://generativelanguage.googleapis.com/v1beta/openai", "ollama": "http://localhost:11434/v1"}
MAX_TOKENS = 8000


class LLMError(Exception):
    """Safe to show: never contains the key, the prompt or the raw reply."""


class Rejected(LLMError):
    """HTTP 400: often a server or model without JSON-schema support."""


@dataclass
class Budget:
    calls: int
    deadline: float
    used: int = 0

    def take(self):
        if self.used >= self.calls:
            raise LLMError("The limit on AI calls for one question was reached.")
        if time.monotonic() >= self.deadline:
            raise LLMError("The time limit for AI reasoning was reached.")
        self.used += 1


@dataclass
class Reply:
    data: Any
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 1
    meta: dict = field(default_factory=dict)


def _base() -> str:
    s = get_settings()
    return (s.llm_base_url or URLS.get(s.llm_provider.lower(), "")).rstrip("/")


def _local(url: str) -> bool:
    return (urlsplit(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def status(data_type: str | None = None) -> dict:
    """Can AI reasoning run? `reason` says why not. Never includes the key."""
    s = get_settings()
    prov, url = s.llm_provider.strip().lower(), _base()
    out = {"available": False, "provider": prov or None, "model": s.llm_model or None, "local": _local(url) if url else None, "reason": None}
    if not prov:
        out["reason"] = "No AI provider is set up."
    elif prov not in URLS:
        out["reason"] = "LLM_PROVIDER must be anthropic, openai, gemini or ollama."
    elif not s.llm_model:
        out["reason"] = "LLM_MODEL is not set."
    elif not out["local"] and not s.llm_api_key:
        out["reason"] = "LLM_API_KEY is not set."
    elif not out["local"] and not url.startswith("https://"):
        out["reason"] = "An outside AI provider must use https."
    elif data_type and data_type != "simulated" and not out["local"] and not s.llm_allow_real_data:
        out["reason"] = "This is a real dataset, and sending its figures to an outside AI provider is switched off."
    else:
        out["available"] = True
    return out


def _schema(model: type[BaseModel]) -> dict:
    """Pydantic schema reduced to what every provider accepts: no references, closed objects, all keys required, no length or range keywords."""
    root = model.model_json_schema()
    defs = root.pop("$defs", {})

    def walk(n):
        if isinstance(n, dict):
            if "$ref" in n:
                return walk(defs[n["$ref"].rsplit("/", 1)[-1]])
            n = {k: ({a: walk(b) for a, b in v.items()} if k == "properties" else walk(v)) for k, v in n.items()
                 if k not in ("title", "default", "minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")}
            if n.get("type") == "object" or "properties" in n:
                n["additionalProperties"] = False
                n["required"] = list(n.get("properties", {}))
            return n
        return [walk(x) for x in n] if isinstance(n, list) else n
    return walk(root)


def _post(url: str, headers: dict, body: dict, budget: Budget) -> dict:
    for attempt in (1, 2):
        budget.take()
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=min(get_settings().llm_timeout_s, max(1.0, budget.deadline - time.monotonic())))
        except httpx.TimeoutException:
            raise LLMError("The AI provider took too long to answer.") from None
        except httpx.HTTPError:
            if attempt == 1:
                continue
            raise LLMError("The AI provider could not be reached.") from None
        if r.status_code == 200:
            try:
                return r.json()
            except ValueError:
                raise LLMError("The AI provider sent an unreadable reply.") from None
        log.warning("LLM provider returned HTTP %s", r.status_code)
        if r.status_code in (429, 500, 502, 503, 504, 529) and attempt == 1:
            time.sleep(2)
            continue
        if r.status_code == 400:
            raise Rejected("The AI provider rejected the request.")
        raise LLMError({401: "The AI provider rejected the key.", 403: "The AI provider refused access.", 404: "The AI model was not found. Check LLM_MODEL.",
                        429: "The AI provider's usage limit was reached."}.get(r.status_code, f"The AI provider returned an error ({r.status_code})."))
    raise LLMError("The AI provider could not be reached.")


def _with_fallback(url, headers, body, plain, budget) -> dict:
    """Ask for a schema-constrained answer; if the server cannot do that, ask again without it. The reply is validated either way."""
    try:
        return _post(url, headers, body, budget)
    except Rejected:
        return _post(url, headers, plain, budget)


def _call(system: str, turns: list[dict], schema: dict, name: str, budget: Budget) -> tuple[str, str, int, int]:
    s = get_settings()
    if s.llm_provider.lower() == "anthropic":
        body = {"model": s.llm_model, "max_tokens": MAX_TOKENS, "system": system, "messages": turns}
        d = _with_fallback(_base() + "/v1/messages", {"x-api-key": s.llm_api_key, "anthropic-version": "2023-06-01"},
                           {**body, "output_config": {"format": {"type": "json_schema", "schema": schema}}}, body, budget)
        if d.get("stop_reason") == "refusal":
            raise LLMError("The AI model declined to answer.")
        if d.get("stop_reason") == "max_tokens":
            raise LLMError("The AI model's answer was cut off.")
        text = "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text")
        u = d.get("usage") or {}
        return text, d.get("model") or "", int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
    hd = {"Authorization": f"Bearer {s.llm_api_key or 'local'}"}
    body = {"model": s.llm_model, "messages": [{"role": "system", "content": system}, *turns], "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}}
    d = _with_fallback(_base() + "/chat/completions", hd, body, {**body, "response_format": {"type": "json_object"}}, budget)
    ch = (d.get("choices") or [{}])[0]
    if ch.get("finish_reason") == "length":
        raise LLMError("The AI model's answer was cut off.")
    m = ch.get("message") or {}
    if m.get("refusal"):
        raise LLMError("The AI model declined to answer.")
    u = d.get("usage") or {}
    return m.get("content") or "", d.get("model") or "", int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)


def complete(system: str, user: str, out: type[BaseModel], budget: Budget) -> Reply:
    """One structured answer. Invalid JSON gets one repair attempt, then fails."""
    schema = _schema(out)
    system += "\n\nReply with one JSON object that follows this schema, and nothing else:\n" + json.dumps(schema)
    turns, ti, to, start = [{"role": "user", "content": user}], 0, 0, budget.used
    for attempt in (1, 2):
        text, model, a, b = _call(system, turns, schema, out.__name__, budget)
        ti, to = ti + a, to + b
        t = text.strip()
        if t.startswith("```"):
            t = t.strip("`").removeprefix("json").strip()
        try:
            data = out.model_validate_json(t)
        except ValidationError as x:
            if attempt == 1:
                why = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'reply'}: {e['msg']}" for e in x.errors()[:5])
                turns += [{"role": "assistant", "content": text or "(empty)"}, {"role": "user", "content": f"That did not follow the schema ({why}). Send the corrected JSON object only."}]
                continue
            raise LLMError("The AI model did not return a usable answer.") from None
        if not model:
            raise LLMError("The AI provider did not say which model answered, so the reply was not used.")
        return Reply(data, model, ti, to, budget.used - start)
    raise LLMError("The AI model did not return a usable answer.")
