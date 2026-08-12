"""JSON file based persistence for chats.

Each chat is stored as its own JSON file named "<chat_id>.json" inside the
STORAGE_PATH directory. There is deliberately no database and no single
combined "chats.json" file - every chat lives in its own file so that reads,
writes and deletes are all independent of each other.
"""
from __future__ import annotations

import json
import os
from typing import List, Optional

from models import Chat

STORAGE_PATH = os.getenv("STORAGE_PATH", "./chats")


class StorageError(Exception):
    """Raised when a chat file cannot be read or written."""


def _ensure_storage_dir() -> None:
    os.makedirs(STORAGE_PATH, exist_ok=True)


def _chat_path(chat_id: str) -> str:
    # Guard against path traversal via a crafted chat_id.
    safe_id = os.path.basename(chat_id)
    return os.path.join(STORAGE_PATH, f"{safe_id}.json")


def save_chat(chat: Chat) -> None:
    """Write a chat to its JSON file, creating the storage dir if needed."""
    _ensure_storage_dir()
    path = _chat_path(chat.id)
    tmp_path = path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(chat.model_dump(), f, indent=2, ensure_ascii=False)
        # Atomic-ish replace to avoid leaving a half-written file if the
        # process is interrupted mid-write.
        os.replace(tmp_path, path)
    except OSError as exc:
        raise StorageError(f"Failed to save chat {chat.id}: {exc}") from exc


def load_chat(chat_id: str) -> Optional[Chat]:
    """Load a chat by id. Returns None if it doesn't exist or is corrupted."""
    path = _chat_path(chat_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return Chat.model_validate(data)
    except (OSError, json.JSONDecodeError, ValueError):
        # Missing file, unreadable file, or invalid JSON/schema - treat as
        # "not found" rather than crashing the request.
        return None


def list_chats() -> List[Chat]:
    """Load every chat found in the storage directory, skipping bad files."""
    _ensure_storage_dir()
    chats: List[Chat] = []
    try:
        filenames = os.listdir(STORAGE_PATH)
    except OSError:
        return chats

    for filename in filenames:
        if not filename.endswith(".json") or filename.endswith(".tmp"):
            continue
        chat_id = filename[: -len(".json")]
        chat = load_chat(chat_id)
        if chat is not None:
            chats.append(chat)

    chats.sort(key=lambda c: c.created_at, reverse=True)
    return chats


def delete_chat(chat_id: str) -> bool:
    """Delete a chat's JSON file. Returns True if it existed and was removed."""
    path = _chat_path(chat_id)
    if not os.path.isfile(path):
        return False
    try:
        os.remove(path)
        return True
    except OSError as exc:
        raise StorageError(f"Failed to delete chat {chat_id}: {exc}") from exc
