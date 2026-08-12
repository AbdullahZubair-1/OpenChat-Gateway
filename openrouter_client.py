"""All communication with the OpenRouter API lives in this module.

Keeping this separate from storage.py and main.py means the rest of the app
never needs to know the shape of OpenRouter's HTTP API - it just calls
`call_openrouter(...)` and gets back either a plain string response or a
raised `OpenRouterError` with an appropriate HTTP status code attached.
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import AsyncGenerator, List

import httpx

from models import Message

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 60.0


class OpenRouterError(Exception):
    """Raised when OpenRouter cannot fulfill a request.

    `status_code` mirrors the HTTP status the API layer should return to the
    client (never OpenRouter's raw error body, to avoid leaking internals).
    """

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def build_messages_payload(messages: List[Message]) -> List[dict]:
    """Convert internal Message objects into the {role, content} shape
    expected by OpenRouter's chat completions endpoint."""
    return [{"role": m.role, "content": m.content} for m in messages]


def _build_request(model: str, messages: List[Message], stream: bool = False) -> tuple[dict, dict]:
    """Build the (payload, headers) pair shared by the plain and streaming
    calls below. Raises OpenRouterError if no API key is configured."""
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise OpenRouterError("Server is missing an OpenRouter API key.", status_code=503)

    payload = {"model": model, "messages": build_messages_payload(messages)}
    if stream:
        payload["stream"] = True
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    return payload, headers


def _raise_for_openrouter_status(status_code: int) -> None:
    """Translate an OpenRouter HTTP status into an OpenRouterError, shared by
    the plain and streaming calls below. No-op for successful responses."""
    if status_code == 429:
        raise OpenRouterError("OpenRouter rate limit exceeded.", status_code=429)
    if status_code in (502, 503):
        raise OpenRouterError("OpenRouter/model provider is temporarily unavailable.", status_code=503)
    if status_code >= 400:
        raise OpenRouterError(f"OpenRouter returned an error (status {status_code}).", status_code=502)


async def call_openrouter(model: str, messages: List[Message]) -> str:
    """Send a chat completion request to OpenRouter and return the assistant
    reply text. Raises OpenRouterError on any failure."""
    payload, headers = _build_request(model, messages)

    try:
        # httpx's per-call timeout only measures the gap between reads, and
        # some free/oversubscribed OpenRouter models trickle occasional
        # keep-alive bytes that reset that gap - so a slow/stuck provider can
        # keep httpx's own timeout from ever firing. asyncio.wait_for enforces
        # a hard wall-clock deadline on top of it so a request can never hang
        # indefinitely.
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await asyncio.wait_for(
                client.post(OPENROUTER_URL, json=payload, headers=headers),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise OpenRouterError("OpenRouter request timed out.", status_code=504) from exc
    except httpx.RequestError as exc:
        raise OpenRouterError("Could not reach OpenRouter.", status_code=502) from exc

    _raise_for_openrouter_status(response.status_code)

    try:
        data = response.json()
    except ValueError as exc:
        raise OpenRouterError("OpenRouter returned an invalid response.", status_code=502) from exc

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise OpenRouterError("OpenRouter response did not contain a reply.", status_code=502) from exc

    if not content or not content.strip():
        raise OpenRouterError("OpenRouter returned an empty reply.", status_code=502)

    return content


async def stream_openrouter(model: str, messages: List[Message]) -> AsyncGenerator[str, None]:
    """Call OpenRouter with stream=True and yield the reply text as it
    arrives, chunk by chunk, instead of waiting for the full response.

    OpenRouter streams Server-Sent Events in the same shape as OpenAI's API:
    each event is a line like `data: {"choices":[{"delta":{"content":"..."}}]}`,
    terminated by a final `data: [DONE]` line. This generator parses those
    lines and yields just the incremental text.
    """
    payload, headers = _build_request(model, messages, stream=True)

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            async with client.stream("POST", OPENROUTER_URL, json=payload, headers=headers) as response:
                _raise_for_openrouter_status(response.status_code)

                got_any_content = False
                async for raw_line in _iter_lines_with_deadline(response, REQUEST_TIMEOUT_SECONDS):
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[len("data:") :].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0]["delta"].get("content")
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue
                    if delta:
                        got_any_content = True
                        yield delta

                if not got_any_content:
                    raise OpenRouterError("OpenRouter returned an empty reply.", status_code=502)
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise OpenRouterError("OpenRouter request timed out.", status_code=504) from exc
    except httpx.RequestError as exc:
        raise OpenRouterError("Could not reach OpenRouter.", status_code=502) from exc


async def _iter_lines_with_deadline(response: httpx.Response, timeout_seconds: float):
    """Wrap response.aiter_lines() so the whole stream is bounded by a hard
    wall-clock deadline, for the same reason call_openrouter() wraps its
    single request in asyncio.wait_for: intermittent keep-alive bytes can
    otherwise keep resetting httpx's own per-read timeout indefinitely."""
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout_seconds
    line_iter = response.aiter_lines()
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise asyncio.TimeoutError()
        try:
            line = await asyncio.wait_for(line_iter.__anext__(), timeout=remaining)
        except StopAsyncIteration:
            return
        yield line
