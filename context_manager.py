"""Context window management.

OpenRouter (like most chat completion APIs) has a maximum number of tokens
that can be sent in a single request. This module estimates how many tokens
a set of messages would use and, if necessary, trims the *outbound* payload
so it fits - without ever touching what is actually stored on disk.

NOTE on token counting accuracy:
tiktoken is designed for OpenAI's tokenizers (e.g. cl100k_base). The models
used by this app are served through OpenRouter and are not OpenAI models, so
their real tokenizers differ. tiktoken is used here only to produce a
*reasonable estimate* of token usage for the trimming heuristic - it is not
guaranteed to exactly match what any given provider will report or bill.
"""
from __future__ import annotations

from typing import List

from models import Message

try:
    import tiktoken

    _ENCODING = tiktoken.get_encoding("cl100k_base")
except Exception:  # pragma: no cover - tiktoken should normally be installed
    _ENCODING = None


def count_tokens(text: str) -> int:
    """Estimate the number of tokens in a piece of text."""
    if _ENCODING is not None:
        try:
            return len(_ENCODING.encode(text))
        except Exception:
            pass
    # Fallback rough estimate: ~4 characters per token.
    return max(1, len(text) // 4)


def count_messages_tokens(messages: List[Message]) -> int:
    # A small fixed overhead is added per message to account for role
    # metadata and message formatting that the raw content length ignores.
    return sum(count_tokens(m.content) + 4 for m in messages)


def trim_messages_to_context(
    messages: List[Message],
    max_context_tokens: int,
    reserved_output_tokens: int,
) -> List[Message]:
    """Return a trimmed copy of `messages` that fits within the context budget.

    Strategy:
    1. Always keep every "system" message - they carry instructions that
       should never be dropped.
    2. Keep the newest non-system messages, working backwards from the most
       recent, until adding another would exceed the budget.
    3. Oldest non-system messages are dropped first from the *outbound*
       payload only. The full history remains untouched in storage.
    """
    budget = max_context_tokens - reserved_output_tokens
    if budget <= 0:
        budget = max_context_tokens  # degrade gracefully instead of sending nothing

    system_messages = [m for m in messages if m.role == "system"]
    other_messages = [m for m in messages if m.role != "system"]

    used = count_messages_tokens(system_messages)

    kept_reversed: List[Message] = []
    for message in reversed(other_messages):
        cost = count_tokens(message.content) + 4
        if used + cost > budget and kept_reversed:
            # Stop once the budget is exceeded, but always keep at least the
            # single newest non-system message so the model has something to
            # respond to.
            break
        used += cost
        kept_reversed.append(message)

    kept = list(reversed(kept_reversed))
    return system_messages + kept
