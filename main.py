"""FastAPI application entry point.

Run with:
    uvicorn main:app --reload

Serves:
    http://127.0.0.1:8000/       -> frontend (index.html)
    http://127.0.0.1:8000/docs   -> Swagger UI
"""
from __future__ import annotations

import json
import os
import uuid

from dotenv import load_dotenv

load_dotenv()  # must run before anything reads OPENROUTER_API_KEY etc.

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from context_manager import trim_messages_to_context
from models import (
    ALLOWED_MODELS,
    Chat,
    ChatSummary,
    CreateChatRequest,
    CreateChatResponse,
    Message,
    ModelsResponse,
    SendMessageRequest,
    SendMessageResponse,
    is_allowed_model,
    utc_now_iso,
)
from openrouter_client import OpenRouterError, call_openrouter, stream_openrouter
from storage import StorageError, delete_chat, list_chats, load_chat, save_chat

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
MAX_CONTEXT_TOKENS = int(os.getenv("MAX_CONTEXT_TOKENS", "100000"))
RESERVED_OUTPUT_TOKENS = int(os.getenv("RESERVED_OUTPUT_TOKENS", "2000"))

# The system prompt is defined here in the backend, not exposed as a field
# in the frontend UI, so it can't be edited or bypassed from the browser.
# Change this string (or DEFAULT_SYSTEM_PROMPT in .env) to adjust the
# assistant's behavior for every new chat.
DEFAULT_SYSTEM_PROMPT = os.getenv(
    "DEFAULT_SYSTEM_PROMPT",
    "Your name is Ana. You are a helpful, concise assistant. If asked your "
    "name, say it's Ana. Reply in plain sentences or short plain lists. "
    "Keep answers brief by default. Do not use markdown tables, headings, "
    "horizontal rules, or emoji, and only use code blocks for actual code.",
)

app = FastAPI(
    title="OpenChat Gateway",
    description=(
        "A local ChatGPT-style chat application. The backend stores chats as "
        "individual JSON files and proxies chat completions to OpenRouter, "
        "keeping the API key server-side at all times."
    ),
    version="1.0.0",
)


@app.exception_handler(StorageError)
async def storage_error_handler(request: Request, exc: StorageError):
    # Never leak filesystem paths or stack traces to the client.
    return JSONResponse(status_code=500, content={"error": "A storage error occurred."})


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # Normalize every HTTPException to the {"error": "..."} shape required
    # by the API spec, instead of FastAPI's default {"detail": "..."}.
    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"error": "Invalid request body."})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # Last-resort catch-all so stack traces are never sent to the client.
    return JSONResponse(status_code=500, content={"error": "An unexpected server error occurred."})


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
@app.get("/models", response_model=ModelsResponse, tags=["models"])
async def get_models() -> ModelsResponse:
    """Return the allowed OpenRouter models and the configured default."""
    return ModelsResponse(models=ALLOWED_MODELS, default_model=DEFAULT_MODEL)


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------
@app.post("/chat", response_model=CreateChatResponse, tags=["chats"])
async def create_chat(body: CreateChatRequest) -> CreateChatResponse:
    """Create a new chat. Falls back to DEFAULT_MODEL if none is given.

    The system prompt is not accepted from the client - it always comes from
    DEFAULT_SYSTEM_PROMPT (defined above, configurable via the
    DEFAULT_SYSTEM_PROMPT env var), so the frontend never needs to - and
    can't - set it.
    """
    model = body.model or DEFAULT_MODEL
    if not is_allowed_model(model):
        raise HTTPException(status_code=400, detail=f"Unsupported model: {model}")

    chat_id = str(uuid.uuid4())
    created_at = utc_now_iso()

    # The system prompt is stored both as chat.system_prompt AND as the
    # first message, so it is always included when building the
    # OpenRouter payload, and always visible in the stored history.
    messages = [Message(role="system", content=DEFAULT_SYSTEM_PROMPT)]

    chat = Chat(
        id=chat_id,
        model=model,
        created_at=created_at,
        system_prompt=DEFAULT_SYSTEM_PROMPT,
        messages=messages,
    )
    save_chat(chat)

    return CreateChatResponse(chat_id=chat_id, model=model, created_at=created_at)


@app.get("/chats", response_model=list[ChatSummary], tags=["chats"])
async def get_chats() -> list[ChatSummary]:
    """Return metadata for every saved chat (no full message history)."""
    chats = list_chats()
    return [
        ChatSummary(
            id=c.id,
            model=c.model,
            created_at=c.created_at,
            message_count=len(c.messages),
        )
        for c in chats
    ]


@app.get("/chat/{chat_id}", response_model=Chat, tags=["chats"])
async def get_chat(chat_id: str) -> Chat:
    """Return the full chat, including complete message history."""
    chat = load_chat(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return chat


@app.delete("/chat/{chat_id}", tags=["chats"])
async def remove_chat(chat_id: str) -> dict:
    """Delete a chat's JSON file."""
    existed = delete_chat(chat_id)
    if not existed:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"success": True, "message": f"Chat {chat_id} deleted."}


def _prepare_outgoing_message(chat_id: str, body: SendMessageRequest) -> tuple[Chat, str, list[Message]]:
    """Shared setup for both the plain and streaming message routes: load
    the chat, validate the message/model, append the user message, and
    build the trimmed outbound payload. Raises HTTPException on any
    validation failure, before either route has touched OpenRouter.

    Model resolution: a `model` in the request body overrides the chat's
    stored default model for this single call only - the chat's stored
    model is never mutated by an override.
    """
    chat = load_chat(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found.")

    if not body.message.strip():
        raise HTTPException(status_code=422, detail="Message cannot be empty.")

    model_for_this_request = body.model or chat.model
    if not is_allowed_model(model_for_this_request):
        raise HTTPException(status_code=400, detail=f"Unsupported model: {model_for_this_request}")

    chat.messages.append(Message(role="user", content=body.message))

    # Build the outbound payload from a trimmed copy of the history so the
    # request stays within the model's context budget. The trimming only
    # affects what gets sent to OpenRouter now - `chat.messages` (which gets
    # saved to disk) keeps the complete, untrimmed conversation.
    outbound_messages = trim_messages_to_context(
        chat.messages,
        max_context_tokens=MAX_CONTEXT_TOKENS,
        reserved_output_tokens=RESERVED_OUTPUT_TOKENS,
    )
    return chat, model_for_this_request, outbound_messages


@app.post("/chat/{chat_id}/message", response_model=SendMessageResponse, tags=["chats"])
async def send_message(chat_id: str, body: SendMessageRequest) -> SendMessageResponse:
    """Send a user message to a chat and get the assistant's reply."""
    chat, model_for_this_request, outbound_messages = _prepare_outgoing_message(chat_id, body)

    try:
        assistant_reply = await call_openrouter(model_for_this_request, outbound_messages)
    except OpenRouterError as exc:
        # Don't save a half-finished exchange (user message with no reply)
        # if the call failed - the user can simply retry.
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    chat.messages.append(Message(role="assistant", content=assistant_reply))
    save_chat(chat)

    return SendMessageResponse(chat_id=chat.id, model=model_for_this_request, response=assistant_reply)


@app.post("/chat/{chat_id}/message/stream", tags=["chats"])
async def send_message_stream(chat_id: str, body: SendMessageRequest) -> StreamingResponse:
    """Same as POST /chat/{chat_id}/message, but streams the assistant's
    reply as Server-Sent Events (one small chunk of text at a time) instead
    of waiting for the full reply before responding. The plain JSON endpoint
    above still exists and works exactly as before - this is an addition,
    not a replacement.

    Each SSE event's `data` field is a JSON object, one of:
      {"delta": "..."}          - a piece of the reply to append
      {"done": true, "model": "..."} - the reply is complete
      {"error": "..."}          - something went wrong; no further events follow
    """
    chat, model_for_this_request, outbound_messages = _prepare_outgoing_message(chat_id, body)

    async def event_stream():
        collected = ""
        try:
            async for delta in stream_openrouter(model_for_this_request, outbound_messages):
                collected += delta
                yield f"data: {json.dumps({'delta': delta})}\n\n"
        except OpenRouterError as exc:
            # The user message was already appended to `chat` in memory, but
            # nothing has been saved to disk yet, so a failed stream simply
            # doesn't persist anything - same behavior as the non-streaming
            # route on failure.
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"
            return
        finally:
            # If the client disconnects mid-stream (e.g. the user clicked
            # "Stop"), this generator is cancelled here rather than reaching
            # the code below - but whatever text arrived before that point
            # is still worth keeping, the same way ChatGPT keeps a stopped
            # reply instead of discarding it. Nothing is saved if the user
            # stopped before any text arrived at all.
            if collected:
                chat.messages.append(Message(role="assistant", content=collected))
                save_chat(chat)

        yield f"data: {json.dumps({'done': True, 'model': model_for_this_request})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Frontend static files (mounted last so it doesn't shadow the API routes)
# ---------------------------------------------------------------------------
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "frontend")


@app.get("/", tags=["frontend"])
async def serve_index() -> FileResponse:
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend")
