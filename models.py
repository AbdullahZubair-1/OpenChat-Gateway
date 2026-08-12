"""Pydantic models and the allowed-model configuration used across the app."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Allowed models configuration
#
# This is the single place that defines which OpenRouter models the app is
# permitted to use. Keeping it here (instead of scattered through the code)
# makes it easy to add/remove models later without touching request logic.
# ---------------------------------------------------------------------------
ALLOWED_MODELS = [
    {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "name": "NVIDIA Nemotron 3 Ultra"},
    {"id": "poolside/laguna-s-2.1:free", "name": "Poolside Laguna S 2.1"},
    {"id": "google/gemma-4-26b-a4b-it:free", "name": "Google Gemma 4 26B A4B"},
]

ALLOWED_MODEL_IDS = {m["id"] for m in ALLOWED_MODELS}


def is_allowed_model(model_id: str) -> bool:
    return model_id in ALLOWED_MODEL_IDS


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Core data model
# ---------------------------------------------------------------------------
Role = Literal["system", "user", "assistant"]


class Message(BaseModel):
    role: Role
    content: str
    timestamp: str = Field(default_factory=utc_now_iso)


class Chat(BaseModel):
    id: str
    model: str
    created_at: str
    system_prompt: Optional[str] = None
    messages: List[Message] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------
class CreateChatRequest(BaseModel):
    model: Optional[str] = None
    # No system_prompt field on purpose: the system prompt is defined in the
    # backend (see DEFAULT_SYSTEM_PROMPT in main.py), not supplied by callers.


class CreateChatResponse(BaseModel):
    chat_id: str
    model: str
    created_at: str


class SendMessageRequest(BaseModel):
    message: str = Field(min_length=1, description="The user's message. Cannot be empty.")
    model: Optional[str] = Field(
        default=None,
        description="Optional model override for this single request only. "
        "Does not change the chat's stored default model.",
    )


class SendMessageResponse(BaseModel):
    chat_id: str
    model: str
    response: str


class ChatSummary(BaseModel):
    id: str
    model: str
    created_at: str
    message_count: int


class ModelInfo(BaseModel):
    id: str
    name: str


class ModelsResponse(BaseModel):
    models: List[ModelInfo]
    default_model: str


class ErrorResponse(BaseModel):
    error: str
