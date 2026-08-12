// OpenChat Gateway frontend logic.
// All requests go through the FastAPI backend - the browser never talks to
// OpenRouter directly and never sees an API key.

const API_BASE = ""; // same-origin, since FastAPI serves this frontend too

const state = {
  models: [],
  defaultModel: null,
  chats: [],       // sidebar summaries
  activeChatId: null,
  activeChat: null, // full chat object for the currently open chat
  sending: false,
  abortController: null, // lets the Stop button cancel the in-flight stream
};

// ---------------------------------------------------------------------
// DOM references
// ---------------------------------------------------------------------
const el = {
  sidebar: document.getElementById("sidebar"),
  sidebarToggle: document.getElementById("sidebar-toggle"),
  chatList: document.getElementById("chat-list"),
  newChatBtn: document.getElementById("new-chat-btn"),
  modelSelect: document.getElementById("model-select"),
  conversation: document.getElementById("conversation"),
  emptyState: document.getElementById("empty-state"),
  thinkingIndicator: document.getElementById("thinking-indicator"),
  messageInput: document.getElementById("message-input"),
  sendBtn: document.getElementById("send-btn"),
  newChatModal: document.getElementById("new-chat-modal"),
  newChatModel: document.getElementById("new-chat-model"),
  newChatCancel: document.getElementById("new-chat-cancel"),
  newChatCreate: document.getElementById("new-chat-create"),
  toastContainer: document.getElementById("toast-container"),
  loadErrorBanner: document.getElementById("load-error-banner"),
  loadErrorText: document.getElementById("load-error-text"),
  loadErrorRetry: document.getElementById("load-error-retry"),
};

// ---------------------------------------------------------------------
// Toasts / friendly error messages
// ---------------------------------------------------------------------
function showToast(message, isError = false) {
  const toast = document.createElement("div");
  toast.className = "toast" + (isError ? " error" : "");
  toast.textContent = message;
  el.toastContainer.appendChild(toast);
  setTimeout(() => toast.remove(), 4500);
}

function friendlyErrorMessage(status, rawMessage) {
  if (status === 404) return "Chat not found.";
  if (status === 400) return "Invalid model selected.";
  if (status === 422) return "Please enter a message.";
  if (status === 429) return "OpenRouter rate limit reached. Please try again later.";
  if (status === 503) return "AI service is temporarily unavailable.";
  if (status === 504) return "Request timed out.";
  if (status === 502) return "AI service is temporarily unavailable.";
  return rawMessage || "Something went wrong. Please try again.";
}

// ---------------------------------------------------------------------
// API helpers
// ---------------------------------------------------------------------
// Shared by api() and streamMessage(): parse a failed response's JSON body
// (if any) and throw the same {status, message} shape both callers expect.
async function throwForFailedResponse(response) {
  let data = null;
  try {
    data = await response.json();
  } catch (_) {
    data = null;
  }
  const rawMessage = data && (data.error || data.detail) ? data.error || data.detail : null;
  throw { status: response.status, message: friendlyErrorMessage(response.status, rawMessage) };
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(API_BASE + path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch (networkErr) {
    throw { status: 0, message: "Could not reach the server." };
  }

  if (!response.ok) {
    await throwForFailedResponse(response);
  }
  return response.json();
}

// ---------------------------------------------------------------------
// Models
// ---------------------------------------------------------------------
// Replaces both model <select> elements' options in one place - used both
// for the real model list and for placeholder/error states.
function setSelectOptions(selects, options) {
  for (const select of selects) {
    select.innerHTML = "";
    for (const opt of options) {
      const optionEl = document.createElement("option");
      optionEl.value = opt.value;
      optionEl.textContent = opt.label;
      select.appendChild(optionEl);
    }
  }
}

function setModelSelectsMessage(text) {
  setSelectOptions([el.modelSelect, el.newChatModel], [{ value: "", label: text }]);
}

async function loadModels() {
  const data = await api("/models");
  state.models = data.models;
  state.defaultModel = data.default_model;

  if (!state.models || state.models.length === 0) {
    setModelSelectsMessage("No models available");
    return;
  }

  setSelectOptions(
    [el.modelSelect, el.newChatModel],
    state.models.map((m) => ({ value: m.id, label: m.name }))
  );
  el.modelSelect.value = state.defaultModel;
  el.newChatModel.value = state.defaultModel;
}

function modelName(modelId) {
  const found = state.models.find((m) => m.id === modelId);
  return found ? found.name : modelId;
}

// ---------------------------------------------------------------------
// Chat list (sidebar)
// ---------------------------------------------------------------------
async function loadChatList() {
  try {
    const chats = await api("/chats");
    state.chats = chats;
    renderChatList();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderChatList() {
  el.chatList.innerHTML = "";
  if (state.chats.length === 0) {
    const empty = document.createElement("div");
    empty.className = "chat-item-meta";
    empty.style.padding = "8px";
    empty.textContent = "No chats yet.";
    el.chatList.appendChild(empty);
    return;
  }

  for (const chat of state.chats) {
    const item = document.createElement("div");
    item.className = "chat-item" + (chat.id === state.activeChatId ? " active" : "");
    item.dataset.chatId = chat.id;

    const info = document.createElement("div");
    info.className = "chat-item-info";

    const title = document.createElement("div");
    title.className = "chat-item-title";
    title.textContent = `Chat ${chat.id.slice(0, 8)}`;

    const meta = document.createElement("div");
    meta.className = "chat-item-meta";
    meta.textContent = `${modelName(chat.model)} · ${chat.message_count} msg${chat.message_count === 1 ? "" : "s"}`;

    info.appendChild(title);
    info.appendChild(meta);

    const deleteBtn = document.createElement("button");
    deleteBtn.className = "chat-item-delete";
    deleteBtn.textContent = "✕";
    deleteBtn.title = "Delete chat";
    deleteBtn.addEventListener("click", (evt) => {
      evt.stopPropagation();
      handleDeleteChat(chat.id);
    });

    item.appendChild(info);
    item.appendChild(deleteBtn);

    item.addEventListener("click", () => openChat(chat.id));
    el.chatList.appendChild(item);
  }
}

// ---------------------------------------------------------------------
// Opening / rendering a chat
// ---------------------------------------------------------------------
async function openChat(chatId) {
  try {
    setConversationLoading();
    const chat = await api(`/chat/${chatId}`);
    state.activeChatId = chatId;
    state.activeChat = chat;
    el.modelSelect.value = chat.model;
    renderChatList();
    renderConversation();
    if (window.innerWidth <= 860) el.sidebar.classList.remove("open");
  } catch (err) {
    showToast(err.message, true);
    if (err.status === 404) {
      state.activeChatId = null;
      state.activeChat = null;
      renderConversation();
      loadChatList();
    }
  }
}

function setConversationLoading() {
  el.conversation.innerHTML = "";
  const loading = document.createElement("div");
  loading.className = "empty-state";
  loading.textContent = "Loading conversation...";
  el.conversation.appendChild(loading);
}

// Creates one message row/line and appends it to the conversation. Returns
// the content <span> so callers (streaming) can keep mutating its text
// without re-rendering the whole conversation on every chunk.
function appendMessageRow(role, content) {
  const row = document.createElement("div");
  row.className = "message-row " + (role === "user" ? "user" : "assistant");

  const line = document.createElement("div");
  line.className = "message-line";

  const roleSpan = document.createElement("span");
  roleSpan.className = "message-role";
  roleSpan.textContent = (role === "user" ? "You" : "Ana") + ": ";

  const contentSpan = document.createElement("span");
  contentSpan.className = "message-content";
  contentSpan.textContent = content;

  line.appendChild(roleSpan);
  line.appendChild(contentSpan);
  row.appendChild(line);
  el.conversation.appendChild(row);
  return contentSpan;
}

function renderConversation() {
  el.conversation.innerHTML = "";

  if (!state.activeChat) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.id = "empty-state";
    empty.innerHTML = "<p>Select a chat or create a new one to get started.</p>";
    el.conversation.appendChild(empty);
    return;
  }

  const visibleMessages = state.activeChat.messages.filter((m) => m.role !== "system");

  if (visibleMessages.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.innerHTML = "<p>No messages yet. Say hello!</p>";
    el.conversation.appendChild(empty);
    return;
  }

  for (const msg of visibleMessages) {
    appendMessageRow(msg.role, msg.content);
  }

  el.conversation.scrollTop = el.conversation.scrollHeight;
}

// ---------------------------------------------------------------------
// New chat modal
// ---------------------------------------------------------------------
function openNewChatModal() {
  if (state.defaultModel && state.models.length > 0) {
    el.newChatModel.value = state.defaultModel;
  }
  el.newChatModal.classList.remove("hidden");
}

function closeNewChatModal() {
  el.newChatModal.classList.add("hidden");
}

async function handleCreateChat() {
  const model = el.newChatModel.value;
  if (!model) {
    showToast("No model selected. Reload the page and try again.", true);
    return;
  }

  el.newChatCreate.disabled = true;
  el.newChatCreate.textContent = "Creating...";
  try {
    // No system_prompt is sent from the frontend on purpose - the default
    // system prompt is configured server-side (see DEFAULT_SYSTEM_PROMPT in
    // main.py) so it can't be tampered with or bypassed from the browser.
    const body = { model };
    const result = await api("/chat", { method: "POST", body: JSON.stringify(body) });

    closeNewChatModal();
    await loadChatList();
    await openChat(result.chat_id);
    showToast("New chat created.");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.newChatCreate.disabled = false;
    el.newChatCreate.textContent = "Create";
  }
}

// ---------------------------------------------------------------------
// Delete chat
// ---------------------------------------------------------------------
async function handleDeleteChat(chatId) {
  const confirmed = window.confirm("Delete this chat? This cannot be undone.");
  if (!confirmed) return;

  try {
    await api(`/chat/${chatId}`, { method: "DELETE" });
    showToast("Chat deleted.");

    const wasActive = state.activeChatId === chatId;
    await loadChatList();

    if (wasActive) {
      state.activeChatId = null;
      state.activeChat = null;
      renderConversation();
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---------------------------------------------------------------------
// Sending messages
// ---------------------------------------------------------------------
function setSending(isSending) {
  state.sending = isSending;
  el.messageInput.disabled = isSending;
  el.sendBtn.textContent = isSending ? "Stop" : "Send";
  el.thinkingIndicator.classList.toggle("hidden", !isSending);
}

// Reads the streaming endpoint's Server-Sent Events one network chunk at a
// time and calls onDelta(text) for each piece of the reply as it arrives,
// so the UI can render it word-by-word instead of waiting for the full
// reply. Returns the complete assembled reply text - including whatever
// arrived so far if `signal` is aborted (the user clicked Stop), rather
// than throwing, so a stopped reply is kept instead of discarded.
async function streamMessage(chatId, message, model, onDelta, signal) {
  let response;
  try {
    response = await fetch(`/chat/${chatId}/message/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, model }),
      signal,
    });
  } catch (networkErr) {
    if (networkErr.name === "AbortError") return "";
    throw { status: 0, message: "Could not reach the server." };
  }

  if (!response.ok) {
    // Validation failures (404/400/422) are returned as plain JSON before
    // any streaming begins, same shape as the non-streaming endpoint.
    await throwForFailedResponse(response);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let fullText = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const rawEvent = buffer.slice(0, boundary).trim();
        buffer = buffer.slice(boundary + 2);
        if (!rawEvent.startsWith("data:")) continue;

        let payload;
        try {
          payload = JSON.parse(rawEvent.slice(5).trim());
        } catch (_) {
          continue;
        }

        if (payload.error) {
          throw { status: 0, message: payload.error };
        }
        if (payload.delta) {
          fullText += payload.delta;
          onDelta(payload.delta);
        }
        if (payload.done) {
          return fullText;
        }
      }
    }
  } catch (err) {
    if (err && err.name === "AbortError") return fullText;
    throw err;
  }

  return fullText;
}

async function handleSendMessage() {
  const text = el.messageInput.value.trim();
  if (!text || state.sending) return;

  if (!state.activeChatId) {
    showToast("Create or select a chat first.", true);
    return;
  }

  const selectedModel = el.modelSelect.value;

  // Optimistically show the user's message right away.
  state.activeChat.messages.push({ role: "user", content: text, timestamp: new Date().toISOString() });
  renderConversation();
  el.messageInput.value = "";
  autoGrowTextarea();

  setSending(true);
  const controller = new AbortController();
  state.abortController = controller;

  // Placeholder assistant message that fills in live as chunks arrive.
  const assistantMsg = { role: "assistant", content: "", timestamp: new Date().toISOString() };
  state.activeChat.messages.push(assistantMsg);
  const contentSpan = appendMessageRow("assistant", "");
  el.conversation.scrollTop = el.conversation.scrollHeight;

  try {
    await streamMessage(
      state.activeChatId,
      text,
      selectedModel,
      (delta) => {
        el.thinkingIndicator.classList.add("hidden");
        assistantMsg.content += delta;
        contentSpan.textContent += delta;
        el.conversation.scrollTop = el.conversation.scrollHeight;
      },
      controller.signal
    );

    if (!assistantMsg.content) {
      if (controller.signal.aborted) {
        // Stopped before anything arrived - just drop the empty bubble,
        // no error to show for something the user chose to do.
        state.activeChat.messages.pop();
        renderConversation();
      } else {
        throw { status: 0, message: "AI service is temporarily unavailable." };
      }
    } else {
      // The backend already saved whatever text arrived (full or, if
      // stopped, partial) - refresh the sidebar's message count either way.
      loadChatList();
    }
  } catch (err) {
    // Roll back the optimistic user message and empty assistant placeholder
    // on failure so the UI matches what's actually stored (the backend
    // never persists a failed exchange).
    state.activeChat.messages.pop();
    state.activeChat.messages.pop();
    renderConversation();
    showToast(err.message, true);
  } finally {
    setSending(false);
    state.abortController = null;
  }
}

function autoGrowTextarea() {
  el.messageInput.style.height = "auto";
  el.messageInput.style.height = Math.min(el.messageInput.scrollHeight, 160) + "px";
}

// ---------------------------------------------------------------------
// Event wiring
// ---------------------------------------------------------------------
el.newChatBtn.addEventListener("click", openNewChatModal);
el.newChatCancel.addEventListener("click", closeNewChatModal);
el.newChatCreate.addEventListener("click", handleCreateChat);
el.newChatModal.addEventListener("click", (evt) => {
  if (evt.target === el.newChatModal) closeNewChatModal();
});

el.sendBtn.addEventListener("click", () => {
  if (state.sending) {
    state.abortController?.abort();
  } else {
    handleSendMessage();
  }
});
el.messageInput.addEventListener("keydown", (evt) => {
  if (evt.key === "Enter" && !evt.shiftKey) {
    evt.preventDefault();
    handleSendMessage();
  }
});
el.messageInput.addEventListener("input", autoGrowTextarea);

el.sidebarToggle.addEventListener("click", () => {
  el.sidebar.classList.toggle("open");
});

// ---------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------
function showLoadError(message) {
  el.loadErrorText.textContent = message;
  el.loadErrorBanner.classList.remove("hidden");
  setModelSelectsMessage("Unavailable - see error above");
}

function hideLoadError() {
  el.loadErrorBanner.classList.add("hidden");
}

async function init() {
  // Opening this file directly (file://...) instead of through the running
  // FastAPI server means every fetch() call below is doomed to fail - the
  // browser blocks a file:// page from making HTTP requests to a server.
  // Detect that specific case up front so the user gets an actionable
  // message instead of a dropdown that hangs on "Loading models..." forever.
  if (window.location.protocol === "file:") {
    showLoadError(
      "This page was opened directly as a file. Start the backend " +
        "(uvicorn main:app --reload) and open http://127.0.0.1:8000/ in your browser instead."
    );
    return;
  }

  hideLoadError();
  try {
    await loadModels();
    await loadChatList();
  } catch (err) {
    showLoadError(
      `Could not load models/chats from the server: ${err.message} ` +
        `Make sure the backend is running (uvicorn main:app --reload) and reachable at ${window.location.origin}.`
    );
  }
}

el.loadErrorRetry.addEventListener("click", init);

init();
