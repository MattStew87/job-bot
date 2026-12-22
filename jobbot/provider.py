"""Transport for bounded, advisory model requests."""

import json
import re
from dataclasses import dataclass

import httpx

RESPONSE_URL = "https://api.openai.com/v1/responses"
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "integer"},
                    "text": {"type": ["string", "null"]},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["item", "text", "citations"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["decisions"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ProviderReply:
    outcome: str
    result: object = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    actual_model: str | None = None
    service_tier: str | None = None
    request_id: str | None = None
    retryable: bool = False


def as_object(value):
    return value if isinstance(value, dict) else {}


def label(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value) else None


class OfflineProvider:
    """The offline provider always abstains. Tests can implement the same interface."""

    def complete(self, request: dict) -> ProviderReply:
        items = json.loads(request["input"])["items"]
        return ProviderReply(
            "completed",
            {"decisions": [{"item": item["item"], "text": None, "citations": []} for item in items]},
            input_tokens=0,
            output_tokens=0,
            cached_input_tokens=0,
        )


def _output(value):
    if not isinstance(value, list):
        return "invalid_output", None
    messages = [as_object(item) for item in value]
    if any(item.get("type") not in ("message", "reasoning") for item in messages):
        return "invalid_output", None
    messages = [item for item in messages if item.get("type") == "message"]
    if len(messages) != 1 or messages[0].get("role") != "assistant":
        return "invalid_output", None
    content = messages[0].get("content")
    if not isinstance(content, list) or len(content) != 1:
        return "invalid_output", None
    item = as_object(content[0])
    if item.get("type") == "refusal":
        return "refused", None
    if item.get("type") == "output_text" and isinstance(item.get("text"), str):
        try:
            return "completed", json.loads(item["text"])
        except (ValueError, RecursionError):
            pass
    return "invalid_output", None


class OpenAIProvider:
    def __init__(self, api_key: str, *, transport: httpx.BaseTransport | None = None):
        self._api_key = api_key
        self._transport = transport

    def complete(self, request: dict) -> ProviderReply:
        try:
            with httpx.Client(
                transport=self._transport, timeout=15.0, trust_env=False, follow_redirects=False
            ) as client:
                response = client.post(
                    RESPONSE_URL, headers={"Authorization": f"Bearer {self._api_key}"}, json=request
                )
        except httpx.TimeoutException:
            return ProviderReply("timeout")
        except httpx.RequestError:
            return ProviderReply("transport_error")

        request_id = label(response.headers.get("x-request-id"))
        if len(response.content) > 128_000:
            return ProviderReply("invalid_response", request_id=request_id)
        try:
            body = as_object(response.json())
        except (ValueError, RecursionError):
            body = {}
        usage = as_object(body.get("usage"))
        details = as_object(usage.get("input_tokens_details"))
        result = None
        retryable = False
        if not response.is_success:
            outcome = f"http_{response.status_code}"
            retryable = response.status_code in (408, 429, 500, 502, 503, 504)
        elif body.get("status") == "completed":
            outcome, result = _output(body.get("output"))
        elif body.get("status") in ("incomplete", "failed", "cancelled"):
            outcome = body["status"]
            retryable = as_object(body.get("error")).get("code") in (
                "server_error",
                "rate_limit_exceeded",
            )
        else:
            outcome = "invalid_response"
        return ProviderReply(
            outcome,
            result,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            cached_input_tokens=details.get("cached_tokens"),
            cache_write_tokens=details.get("cache_write_tokens"),
            actual_model=label(body.get("model")),
            service_tier=label(body.get("service_tier")),
            request_id=request_id,
            retryable=retryable,
        )
