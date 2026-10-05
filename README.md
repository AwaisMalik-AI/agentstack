# AgentStack

Production-oriented **backend** for defining agents with tools, composing **orchestrations** (sequential, parallel, router, conditional), executing with **shared session context**, and recording a full **ReAct execution trace** (think → tool call → tool result → response).

**Latest:** Crew-style multi-agent handoffs (`/api/crews`) with shared memory, optional LLM calls, and a Celery worker (`agentstack.run_crew`). Presets: `support` (triage → resolver → QA) and `research` (scout → analyst → critic).

---

## Architecture (ASCII)

```
  +------------------+     +-------------------+
  | Agent definitions|     | Tool definitions  |
  | (prompt, LLM,    |     | (api, SQL, code,  |
  |  tool names[])   |     |  search, files)   |
  +---------+--------+     +---------+---------+
            |                        |
            v                        v
  +--------------------------------------------------+
  |            Orchestration (flow graph)            |
  |  sequential | parallel | router(LLM)| conditional|
  +------------------------+-------------------------+
                           |
                           v
                  +--------+---------+
                  | ExecutionSession |
                  | pending→running→  |
                  | completed/failed  |
                  +--------+---------+
                           |
           +---------------+---------------+
           v               v               v
   +---------------+ +------------+ +---------------+
   |ExecutionTrace | |SharedContext| | LLM + Tools  |
   | think/tool_*  | | key/value   | | (ReAct loop)  |
   +---------------+ +------------+ +---------------+
```

---

## Agent execution flow (ReAct)

Each agent runs a loop until it produces a final answer or hits limits:

1. **Think** — LLM step with optional tool definitions (function calling).
2. **Act** — If the model requests tools, the **ToolExecutor** runs them (HTTP, read-only SQL, restricted code, search, scoped file IO).
3. **Observe** — Tool results are appended to the message list; the loop continues.
4. **Response** — When the model returns text without tool calls, the run completes and the trace records a `response` step.

Limits are controlled by `max_iterations` on the agent and `MAX_AGENT_EXECUTION_TIME` / `MAX_TOOL_RETRIES` in settings.

---

## Orchestration types

| Type | Behavior |
|------|----------|
| **sequential** | Agents run in `order`; each step receives the previous agent’s output wrapped with the original input. |
| **parallel** | Agents run concurrently (each uses its own DB session); outputs are merged into shared context under `parallel_outputs`. |
| **router** | An LLM reads `routing_config` (optional custom system prompt) and must return JSON `{"agent_id": "<uuid>"}`; that agent runs once. |
| **conditional** | Rules from `routing_config.rules`: first match on `{ "field", "equals", "agent_id" }` wins; otherwise the first agent in the list runs. |

---

## Tool types

| `tool_type` | Purpose |
|-------------|---------|
| `api_call` | `httpx` to `config.endpoint` / method / headers / body. |
| `database_query` | Read-only `SELECT` only; uses the API DB session. |
| `code_execution` | `RestrictedPython` eval over `input_data` / configured snippet. |
| `file_operation` | Read/write under `config.allowed_root` with path containment checks. |
| `search` | `mode: web` (HTTP to configurable URL) or `internal` scan of `config.documents`. |
| `custom` | Placeholder for extensions (e.g. worker plugins). |

---

## Execution trace example

Conceptual trace for one agent turn:

```json
[
  {"step": 1, "action": "think", "content": "I should call the search tool.", "tokens_used": 120},
  {"step": 2, "action": "tool_call", "tool_name": "internal_search", "tool_input": {"query": "pricing"}},
  {"step": 3, "action": "tool_result", "tool_name": "internal_search", "tool_output": {"hits": []}},
  {"step": 4, "action": "think", "content": "{\"answer\": \"No pricing doc found.\"}"},
  {"step": 5, "action": "response", "content": "{\"answer\": \"No pricing doc found.\"}"}
]
```

Retrieve via `GET /api/executions/{id}/trace`.

---

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/auth/register` | Register user (`admin` or `developer`). |
| POST | `/api/auth/token` | OAuth2-style JWT (JSON body email/password). |
| GET | `/api/auth/me` | Current user. |
| CRUD | `/api/agents` | Agent definitions. |
| POST | `/api/agents/{id}/test` | Queue or sync-run single agent (`sync: true` runs inline). |
| CRUD | `/api/tools` | Tool definitions. |
| POST | `/api/tools/{id}/test` | Execute tool once with sample input. |
| CRUD | `/api/orchestrations` | Flow definitions. |
| POST | `/api/orchestrations/{id}/execute` | Start run (`sync: true` inline). |
| GET | `/api/orchestrations/{id}/executions` | List runs for that orchestration. |
| GET | `/api/executions` | List current user’s sessions. |
| GET | `/api/executions/{id}` | Session + nested traces + shared context. |
| GET | `/api/executions/{id}/trace` | Ordered trace steps. |
| GET | `/api/executions/{id}/context` | Raw shared-context rows. |
| GET | `/api/monitoring/health` | DB connectivity (no auth). |
| GET | `/api/monitoring/stats` | Aggregates (auth required). |
| GET | `/` | Service metadata. |
| GET | `/docs` | OpenAPI UI. |

---

## Tech stack

- **FastAPI**, **SQLAlchemy 2**, **PostgreSQL** (JSONB), **Pydantic v2** / **pydantic-settings**
- **Celery** + **Redis** for async execution
- **httpx**, **OpenAI** / **Anthropic** SDKs, **Ollama** via HTTP
- **RestrictedPython** for sandboxed tool code paths
- **JWT** auth (Bearer token)

---

## Project structure

```
app/
  main.py                 # FastAPI app
  core/                   # config, database, security, deps
  models/                 # SQLAlchemy models
  schemas/                # Pydantic I/O models
  api/routes/             # HTTP routers
  services/
    agents/               # BaseAgent, ToolExecutor
    orchestrator.py       # flow dispatcher + run_execution_session
    context_manager.py    # versioned session context
    llm_client.py         # provider abstraction
  tasks/                  # Celery app + execution tasks
tests/
```

---

## Quick start (local)

1. Copy `.env.example` to `.env` and set at least **SECRET_KEY** (32+ chars), **DATABASE_URL**, and LLM-related variables as needed.
2. Create a virtualenv, `pip install -r requirements.txt`.
3. Ensure PostgreSQL is running and matches `DATABASE_URL`.
4. `uvicorn app.main:app --reload`
5. Register a user, obtain a token from `/api/auth/token`, call APIs with `Authorization: Bearer <token>`.

Async runs require **Redis** and a Celery worker:

```bash
celery -A app.tasks.celery_app:celery_app worker -l INFO
```

---

## Docker

Copy `.env.example` → `.env` (required for `env_file` in Compose), then:

```bash
docker compose up --build
```

Services: **api** (port 8000), **worker**, **db**, **redis**. Point `LLM_BASE_URL` at your host LLM (e.g. Ollama) when running containers on Windows/Mac (`host.docker.internal`).

---

## Scaling notes

- Run **multiple Celery workers** and partition queues by orchestration priority as you grow.
- Replace `Base.metadata.create_all` with **Alembic** migrations for production schema lifecycle.
- Use a managed PostgreSQL + Redis; tune `pool_size` / `max_overflow` on the engine.
- Tool **api_call** and **parallel** agents are network- and DB-sensitive — enforce timeouts (configured per tool) and rate limits at the gateway.

---

## License

Open-source style portfolio project — choose a license (e.g. MIT) when publishing.
