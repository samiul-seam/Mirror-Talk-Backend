# Mirror Chat

Personal AI twin and private inbox app. Each account has its own confirmed memory. Chat memory is isolated by owner; a conversation is only learned when that owner presses **AI-কে শেখাও**. The extracted facts are saved to that account's memory. The AI does not train a model; it uses retrieved memories as prompt context (RAG).

## Included

- Django REST API with JWT registration/login and per-user access checks.
- Personal AI conversation, normal user inboxes, per-user AI reply toggle.
- Owner-scoped memory create/list/edit/delete and conversation-based memory learning.
- React/Vite Bengali interface with a persistent conversation list, friend search, inbox pinning, chat and memory pages.
- Owner-scoped memory extraction and question-relevant retrieval for each user's AI twin.
- OpenAI-compatible chat completion adapter. The local fallback handles greetings and explicit memory statements; natural AI replies need `LLM_API_KEY`.
- AI replies run after the user message returns. Django Channels sends live updates. Local single-process development uses the in-memory channel layer; Redis can be configured for multiple workers.

## Run locally

1. Backend, from this directory:

   ```powershell
   .\venv\Scripts\Activate.ps1
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   pip install -r requirements.txt
   python manage.py migrate
   daphne.exe -b 0.0.0.0 -p 8000 mirror_talk.asgi:application
   ```

2. Frontend, from `Frontend`:

   ```powershell
   npm install
   npm run dev
   ```

3. Open the Vite URL shown in the terminal (normally `http://localhost:5173`). Set `LLM_API_KEY` in the backend `.env` for natural replies and full conversation extraction. `LLM_BASE_URL` can point to an OpenAI-compatible API. Do not paste the key into source code or chat.

For local single-process development, Channels uses its in-memory layer and needs no Redis process. Set `CHANNEL_REDIS_URL` (or the legacy `REDIS_URL`) to a healthy Redis instance when running multiple Daphne workers or deploying.

The frontend lives in a separate local Git repository under `Frontend/`. Add its GitHub URL here after creating the remote.

## API

- `POST /api/auth/register/` and `POST /api/auth/token/`
- `GET/PATCH /api/users/me/`; `GET /api/users/?q=...`
- `GET/POST /api/conversations/` (create with `{ "username": "..." }` or `{ "is_personal_ai": true }`)
- `GET /api/users/?q=...` (search a person to start an inbox)
- `GET /api/ai/status/` (reports whether an LLM key is configured)
- `GET/POST /api/conversations/{id}/messages/`
- `POST /api/conversations/{id}/learn/` (extract owner facts from new messages)
- `POST /api/conversations/{id}/toggle-ai/`; `POST /api/conversations/{id}/pin/`
- `GET/POST /api/memories/`; `PATCH/DELETE /api/memories/{id}/`
- `POST/DELETE /api/memory-candidates/{id}/` (approve/edit or dismiss)

JWT: `Authorization: Bearer <access token>`.
WebSocket: `ws://127.0.0.1:8000/ws/chat/{conversation_id}/?token=<access token>`.

## Current boundaries

The project is a local MVP. It uses SQLite and synchronous LLM calls. Real extraction and contextual replies need an LLM key; without one, a transparent fallback answers only from existing memory and learning returns zero candidates. For production, configure a production database, restrict CORS/hosts, use HTTPS and secret management, add rate limits and asynchronous jobs, and establish consent/retention rules for third-party inbox data. SaaS billing/tenant admin is not included.
