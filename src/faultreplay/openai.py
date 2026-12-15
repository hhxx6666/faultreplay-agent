"""Zero-dependency OpenAI Responses API adapter for FaultReplay (`faultreplay.openai:suggest`)."""

from __future__ import annotations

import json
import math
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .replay import InputError

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
DEFAULT_TIMEOUT_SECONDS = 45.0

REMOVAL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["remove_ids"],
    "properties": {
        "remove_ids": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


def openai_responses_url(base_url: str | None = None) -> str:
    raw = (base_url if base_url is not None else os.environ.get("OPENAI_BASE_URL", "")).strip()
    base = (raw or DEFAULT_OPENAI_BASE_URL).rstrip("/")
    if base.lower().endswith("/responses"):
        base = base[: -len("/responses")].rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InputError("OPENAI_BASE_URL must be an http or https URL")
    return f"{base}/responses"


def _resolve_timeout(timeout: float | None) -> float:
    raw = timeout
    if raw is None:
        env_value = os.environ.get("OPENAI_TIMEOUT", "").strip()
        if not env_value:
            return DEFAULT_TIMEOUT_SECONDS
        raw = env_value
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise InputError("OPENAI_TIMEOUT must be a positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise InputError("OPENAI_TIMEOUT must be a positive number")
    return value


def _extract_response_text(payload: object) -> str:
    if not isinstance(payload, dict):
        raise InputError("OpenAI response payload must be a JSON object")
    status = payload.get("status")
    if status is not None and status != "completed":
        raise InputError(f"OpenAI response did not complete (status={status!r})")

    pieces: list[str] = []
    output = payload.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    pieces.append(part["text"])

    text = "".join(pieces).strip()
    if not text and isinstance(payload.get("output_text"), str):
        text = payload["output_text"].strip()
    if not text:
        raise InputError("OpenAI response did not contain output_text")
    return text


def suggest(
    system_prompt: str,
    message_json: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
) -> str:
    """Propose one batch of event IDs to remove via an OpenAI-compatible Responses API."""
    resolved_key = (api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")).strip()
    if not resolved_key:
        raise InputError("OPENAI_API_KEY is not set")
    resolved_model = (model if model is not None else os.environ.get("OPENAI_MODEL", "")).strip() or DEFAULT_OPENAI_MODEL
    resolved_timeout = _resolve_timeout(timeout)
    endpoint = openai_responses_url(base_url)

    body = {
        "model": resolved_model,
        "instructions": system_prompt,
        "input": message_json,
        "store": False,
        "max_output_tokens": 800,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "faultreplay_removal",
                "strict": True,
                "schema": REMOVAL_SCHEMA,
            }
        },
    }
    request = Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("Authorization", f"Bearer {resolved_key}")

    try:
        with urlopen(request, timeout=resolved_timeout) as response:
            data = json.load(response)
    except HTTPError as exc:
        exc.close()
        raise InputError(f"OpenAI HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise InputError("OpenAI request failed or returned invalid JSON") from exc

    return _extract_response_text(data)
