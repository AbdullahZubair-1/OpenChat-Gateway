# OpenChat Gateway

A local, ChatGPT-style chat application. It runs entirely on your machine
except for the actual LLM calls, which are proxied through
[OpenRouter](https://openrouter.ai/).

- **Backend:** Python + FastAPI, serving both a JSON API and the frontend files.
- **Frontend:** plain HTML + CSS + vanilla JavaScript (no frameworks).
- **Storage:** one JSON file per chat on local disk. No database.
- **LLM access:** OpenRouter, using three fixed free models.

---

## 1. Project overview

You type a message in the browser. The frontend sends it to the FastAPI
backend. The backend loads the chat's history from a JSON file, appends the
new message, trims the conversation if it's too large for the model's
context window, sends it to OpenRouter, and saves the assistant's reply back
into the same JSON file. The backend then returns the reply to the browser.

The OpenRouter API key lives only in the backend's `.env` file. It is never
sent to, or readable by, the browser.

## 2. Architecture

```
Browser
   |  HTML/CSS/JS (frontend/)
   v
FastAPI backend (main.py)
   |  \
   |   -> storage.py            (JSON file persistence)
   |   -> context_manager.py    (context window trimming)
   |   -> openrouter_client.py  (calls OpenRouter)
   v
OpenRouter API
   |
   v
Selected LLM (Nemotron / Laguna / Gemma)
```

## 3. Backend

- `main.py` - FastAPI app, routes, error handling, and static file serving.
- `models.py` - Pydantic models (`Chat`, `Message`, request/response
  schemas) and the `ALLOWED_MODELS` configuration.
- `storage.py` - Reads/writes chat JSON files (`load_chat`, `save_chat`,
  `list_chats`, `delete_chat`).
- `context_manager.py` - Estimates token counts (via `tiktoken`) and trims
  the *outbound* message list so it fits inside the model's context budget.
- `openrouter_client.py` - Builds the OpenRouter request payload and makes
  the actual HTTP call, translating failures into clean HTTP errors.

## 4. Frontend

- `frontend/index.html` - page structure: sidebar, chat area, input bar,
  "new chat" modal.
- `frontend/style.css` - dark, responsive ChatGPT-style styling.
- `frontend/app.js` - all API calls (`fetch`), rendering, and UI state. No
  build step, no framework - just vanilla JS.

The frontend never talks to OpenRouter. Every request goes through the
FastAPI backend.

## 5. Project structure

```
OpenChat Gateway/
├── main.py
├── models.py
├── storage.py
├── openrouter_client.py
├── context_manager.py
├── requirements.txt
├── .env
├── .env.example
├── .gitignore
├── chats/                 <- one JSON file per chat, created automatically
└── frontend/
    ├── index.html
    ├── style.css
    └── app.js
```

## 6. Installation (Windows PowerShell)

```powershell
cd "OpenChat Gateway"
python -m venv .venv
```

## 7. Virtual environment

Activate it normally:

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation with an execution-policy error, you do
**not** need to activate the venv at all - just call the venv's Python
directly for every command:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

## 8. `.env` setup

Copy the example file and fill in your key:

```powershell
copy .env.example .env
```

`.env` contents:

```
OPENROUTER_API_KEY=your_key_here
DEFAULT_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
STORAGE_PATH=./chats
MAX_CONTEXT_TOKENS=100000
RESERVED_OUTPUT_TOKENS=2000
```

`.env` is listed in `.gitignore`, so it is never committed.

## 9. OpenRouter API key

Get a free key at https://openrouter.ai/keys and paste it into `.env` as
`OPENROUTER_API_KEY`. The key is read only by the backend
(`openrouter_client.py` via `os.getenv`) and is never sent to the frontend
in any API response.

## 10. Starting the server

```powershell
python -m pip install -r requirements.txt
uvicorn main:app --reload
```

Then open:

- Frontend: http://127.0.0.1:8000/
- Swagger docs: http://127.0.0.1:8000/docs

## 11. API routes

| Method | Path                         | Description                                   |
|--------|-------------------------------|------------------------------------------------|
| GET    | `/models`                     | List allowed models + the default model       |
| POST   | `/chat`                       | Create a new chat                              |
| GET    | `/chats`                      | List chat metadata (id, model, created_at, message_count) |
| GET    | `/chat/{chat_id}`             | Get full chat history                          |
| POST   | `/chat/{chat_id}/message`     | Send a message, get the full assistant reply in one response |
| POST   | `/chat/{chat_id}/message/stream` | Same as above, but streams the reply as Server-Sent Events (see section 12a) |
| DELETE | `/chat/{chat_id}`             | Delete a chat                                  |

Full request/response schemas are documented interactively at `/docs`.

## 12. Model switching

Every chat has a default model, set at creation time (or `DEFAULT_MODEL` if
none is given). When sending a message, you can optionally include a
`model` field to use a *different* model for that single request:

```json
{ "message": "Explain this code", "model": "google/gemma-4-26b-a4b-it:free" }
```

This override is used only for that one call - it is **not** written back
to the chat's stored `model` field. The frontend's model dropdown lets you
pick the model for each message you send.

Only these three models are allowed (configured in `models.py`, in
`ALLOWED_MODELS`):

- `nvidia/nemotron-3-ultra-550b-a55b:free` - "NVIDIA Nemotron 3 Ultra" (default)
- `poolside/laguna-s-2.1:free` - "Poolside Laguna S 2.1"
- `google/gemma-4-26b-a4b-it:free` - "Google Gemma 4 26B A4B"

Any other model ID is rejected with `400 Bad Request`.

## 12a. Streaming responses

The frontend sends messages to `POST /chat/{chat_id}/message/stream`, which
returns the assistant's reply as it's generated (Server-Sent Events) instead
of waiting for the full text - the reply appears word-by-word in the UI, the
same way ChatGPT's does. Each SSE event's `data` field is a small JSON
object:

```
data: {"delta": "Hello"}
data: {"delta": " there"}
data: {"done": true, "model": "google/gemma-4-26b-a4b-it:free"}
```

or, if something goes wrong mid-stream:

```
data: {"error": "OpenRouter rate limit exceeded."}
```

The plain non-streaming `POST /chat/{chat_id}/message` endpoint still exists
and works exactly as before - use it directly (e.g. from `curl` or Swagger)
if you just want the complete reply in one response.

**Stopping a reply mid-generation:** the frontend cancels the in-flight
`fetch()` (via `AbortController`) when you click **Stop**. On the backend,
`send_message_stream`'s generator is cancelled when the client disconnects;
a `finally` block saves whatever text had already arrived before that point,
so a stopped reply is kept in the chat's history instead of being discarded
- the same way ChatGPT handles it. Nothing is saved if you stop before any
text arrives at all.

The system prompt (`DEFAULT_SYSTEM_PROMPT` in `main.py` / `.env`) asks the
model to keep replies short and in plain text - no markdown tables,
headings, or emoji - so responses read like a normal chat instead of a
formatted document. This is a request to the model, not a hard guarantee;
some models follow formatting instructions more strictly than others.

## 13. JSON storage

Each chat is one file: `chats/<uuid>.json`. There is no combined
`chats.json` and no database. `storage.py` provides `load_chat`,
`save_chat`, `list_chats`, and `delete_chat`, and creates the `chats/`
directory automatically if it doesn't exist. Writes go to a temporary file
first and are then moved into place, so a crash mid-write can't corrupt an
existing chat file. Corrupted or unreadable files are treated as "not
found" rather than crashing the server.

## 14. Context window management

Before every OpenRouter call, `context_manager.trim_messages_to_context`
estimates the token count of the conversation (using `tiktoken`'s
`cl100k_base` encoding as an approximation - OpenRouter's actual models use
their own tokenizers, so this is an estimate, not an exact count) and:

1. Always keeps all `system` messages.
2. Keeps as many of the newest non-system messages as fit within
   `MAX_CONTEXT_TOKENS - RESERVED_OUTPUT_TOKENS`.
3. Drops the oldest non-system messages from the *outbound* payload only.

The full conversation is always preserved in the JSON file on disk -
trimming only affects what is sent to OpenRouter for a given request.

## 15. Error handling

All errors are returned as clean JSON: `{ "error": "..." }`. No stack
traces or secrets are ever included.

| Status | Meaning                                    |
|--------|---------------------------------------------|
| 400    | Unsupported/invalid model                   |
| 404    | Chat not found                              |
| 422    | Invalid request body (e.g. empty message)   |
| 429    | OpenRouter rate limit exceeded              |
| 502    | OpenRouter/network failure                  |
| 503    | Model/provider temporarily unavailable      |
| 504    | OpenRouter request timed out                |

## 16. Frontend usage

- Click **+ New Chat**, pick a model, then **Create**. (The system prompt is
  fixed server-side - see section 12a - so there's no field for it here.)
- Pick a model from the top-bar dropdown before sending a message - each
  message can use a different model.
- Type a message and press **Enter** to send (**Shift+Enter** for a new
  line).
- While Ana is replying, the **Send** button becomes a **Stop** button -
  click it to cancel the reply mid-generation. Whatever text arrived before
  you stopped it is kept, both on screen and saved to the chat, the same way
  ChatGPT keeps a stopped reply instead of discarding it.
- Click any chat in the sidebar to load it; the active chat is highlighted.
- Click the **✕** on a chat to delete it (with a confirmation prompt).
- On small screens, use the **☰** button to open/close the sidebar.

## 17. Testing

Manually tested against the routes below (see also section 18, curl
examples). A short summary of what was tested and observed:

1. `POST /chat` - creates a chat with the default model when none is
   given; rejects unsupported models with `400`.
2. `GET /chats` - returns metadata for all saved chats.
3. `GET /chat/{chat_id}` - returns full history; `404` for an unknown id.
4. `POST /chat/{chat_id}/message` - sent 3 messages to the same chat,
   overriding the model each time (Nemotron -> Gemma -> Laguna) and
   confirmed each response's `model` field matched the override, while the
   chat's stored default model stayed unchanged.
5. `DELETE /chat/{chat_id}` - deletes the file; a second delete returns
   `404`.
6. `GET /models` - returns the three configured models and the default.
7. Restarted the server and confirmed a previously created chat's full
   history was still loadable from disk afterward.
8. Sent an empty message (`""`) and got `422`.
9. Sent a message with an invalid model id and got `400`.
10. Confirmed no response body, static file, or page source ever contains
    the OpenRouter API key.
11. `POST /chat/{chat_id}/message/stream` - confirmed via `curl -N` that the
    reply arrives as multiple small `data: {"delta": "..."}` events ending in
    `data: {"done": true, ...}`, and that the reassembled text matches what
    ends up saved in the chat's JSON file. Also drove the actual frontend
    with a headless browser and confirmed the assistant bubble's text grows
    incrementally while the request is in flight, rather than appearing all
    at once.

## 18. curl examples (Windows PowerShell / cmd)

Create a chat:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/chat" ^
  -H "Content-Type: application/json" ^
  -d "{\"model\":\"nvidia/nemotron-3-ultra-550b-a55b:free\"}"
```

Send a message (with a model override):

```powershell
curl.exe -X POST "http://127.0.0.1:8000/chat/CHAT_ID/message" ^
  -H "Content-Type: application/json" ^
  -d "{\"message\":\"Explain FastAPI\",\"model\":\"google/gemma-4-26b-a4b-it:free\"}"
```

Get a chat:

```powershell
curl.exe "http://127.0.0.1:8000/chat/CHAT_ID"
```

List chats:

```powershell
curl.exe "http://127.0.0.1:8000/chats"
```

Delete a chat:

```powershell
curl.exe -X DELETE "http://127.0.0.1:8000/chat/CHAT_ID"
```

Get models:

```powershell
curl.exe "http://127.0.0.1:8000/models"
```

Replace `CHAT_ID` with an actual chat id returned by `POST /chat`.

## Limitations and assumptions

- Token counts sent to OpenRouter are **estimates** (via `tiktoken`'s
  `cl100k_base` encoding), since the exact tokenizers used by the
  Nemotron/Laguna/Gemma models are not necessarily identical to OpenAI's.
- No authentication/multi-user support - this is a single-user local tool.
- No database - not needed at this scale, and explicitly out of scope.
- The three model IDs are illustrative names as specified; if OpenRouter
  changes or retires a model id, update `ALLOWED_MODELS` in `models.py`.
- In testing, `nvidia/nemotron-3-ultra-550b-a55b:free` was noticeably
  slower/less reliable on OpenRouter's free tier than the other two models
  (sometimes 60-90+ seconds, sometimes an error) - that's an OpenRouter/model
  availability characteristic, not a bug in this app. A request that hangs
  past `REQUEST_TIMEOUT_SECONDS` (60s, in `openrouter_client.py`) now always
  fails cleanly with a `504` instead of hanging indefinitely.
