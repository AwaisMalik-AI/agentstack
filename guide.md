# AgentStack — maintainer guide

Internal notes for operating and extending the codebase (framework + customer support use case).

## Environment

All secrets and URLs come from environment variables (see `app/core/config.py`, `.env.example`). Never commit `.env`.

Key variables for support / RAG:

- `VECTOR_DB_URL` — Chroma HTTP API (e.g. `http://localhost:8100` on the host, `http://chroma:8000` inside compose).
- `CHROMA_COLLECTION`, `EMBEDDING_MODEL` — vector collection and sentence-transformers model id.

## Database

`app/main.py` startup calls `create_all` for convenience. For production, generate migrations with Alembic and remove reliance on `create_all`.

Support tables live in `app/models/support.py` (`conversations`, `messages`, `knowledge_*`, `support_tickets`, `crm_contacts`, `support_decision_logs`). Framework tables remain in `app/models/agent.py`.

## Celery

- App object: `app.tasks.celery_app:celery_app`
- Tasks: `app.tasks.execution_tasks` (`run_agent_task`, `run_orchestration_task`) call `run_execution_session`.
- Support: `app.tasks.support_tasks` — `scheduled_followup`, `daily_summary_generation` (CRM summary sync for recently updated conversations).
- Worker must see the same `DATABASE_URL`, LLM, and `VECTOR_DB_URL` as the API.

## LLM providers

- **OpenAI**-compatible tool loops are the most exercised path in `BaseAgent` (message shape with `tool_calls` / `tool` roles).
- **Anthropic** and **Ollama** are supported in `LLMClient` for chat; multi-turn tool history may need normalization for non-OpenAI APIs in advanced scenarios.
- Set `LLM_PROVIDER` and optional `LLM_BASE_URL` (Ollama default `http://localhost:11434` outside Docker).
- Support agents (`app/usecases/support/llm_utils.complete_text`) use `LLMClient` without tools for routing, RAG answering, supervisor QA, and ticket title generation.

## Threading (framework orchestrator)

`run_parallel` opens a **new SQLAlchemy session per thread** — do not share one `Session` across workers.

## Router flows (framework)

`routing_config` may include `system_prompt` to override the default JSON-only routing instruction. The model must return parseable JSON with `agent_id`.

## Conditional flows (framework)

`routing_config.rules`: list of `{ "field": "key_or.dotted", "equals": <value>, "agent_id": "<uuid>" }`. Dot paths index into `input_data` only.

## Support orchestration

- Entry: `SupportOrchestrator.process_message` in `app/usecases/support/orchestrator.py`.
- Persist the **customer** `Message` before invoking the orchestrator (see `app/api/routes/conversations.py`).
- Router output uses keys `intent`, `next_agent`, `confidence` (see `SupportRouterAgent`).
- Supervisor outcomes: `send`, `escalate`, `review` (+ optional `modified_response`).
- Audit: `SupportDecisionLog` rows for `router` and `supervisor` (and embed specialist metadata in `tool_calls` JSON).

## RAG / Chroma

- Ingestion: `KnowledgeRAGAgent.ingest_document` — chunks (tiktoken with char fallback), embeddings, Postgres rows, optional Chroma upsert.
- Query: prefers Chroma similarity; if Chroma is down, falls back to brute-force cosine over stored vectors (bounded query size).
- **LangChain** packages are included for optional text pipelines; core path does not require LCEL.

## Adding a custom tool type (framework)

1. Extend `ToolType` enum and migration (when using Alembic).
2. Implement branch in `ToolExecutor._dispatch`.
3. Document config shape in README tool table.

## Prometheus

- Scrape `GET /api/monitoring/metrics`.
- Counter `SUPPORT_CUSTOMER_MESSAGES` increments when a **customer** message completes the support pipeline (`conversations.send_message`).

## pytest

`pytest.ini` disables the optional `langsmith` pytest plugin (`-p no:langsmith`) to avoid environment-specific dependency conflicts when LangChain packages are installed.
