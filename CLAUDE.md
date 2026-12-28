# AI Research Assistant

Multi-agent RAG over ~200 arXiv papers. `backend/`: FastAPI, LangGraph, Postgres + pgvector.
`frontend/`: Next.js client of the backend's SSE API. Hosted on Render, Neon, and Vercel;
Render's `autoDeploy` ships every push to `main`.

## Testing (cheapest first; stop when it answers the question)

1. `scripts/check.sh`: lint, types, and all tests, one line per check. Free. Needs Docker.
   Add `--full` for the frontend build and dependency audits.
2. One backend test: start a pgvector container, set `TEST_DATABASE_URL`, then
   `cd backend && uv run pytest -q tests/test_x.py`.
3. Live: `curl -m 100 https://rag-backend-meew.onrender.com/health`. A cold start takes ~45 s.
4. Evals cost OpenAI money, so ask first. Needed only after changing models, prompts, or
   retrieval. From `backend/`, with the corpus database running and `LLM_BUDGET_USD` set as a cap:
   - `uv run python -m evals.guardrails` (red team, ~$0.03)
   - `uv run python -m evals.run --pipeline agents` (72 questions, ~15 min; run in background)

## Saving tokens

- Don't read `backend/evals/results/*.json` (4,000+ lines each), `uv.lock`, or
  `package-lock.json`. Read the matching `.md` report, or extract fields with a script.
- Pipe builds and evals through `tail`; don't re-read files that haven't changed.
- Start from (in `backend/`): `app/agents/graph.py` (pipeline), `app/llm/chat.py` (models, prices, budget),
  `app/api/` (endpoints, limits), `app/config.py` (settings),
  `frontend/src/components/ChatWindow.tsx` (UI). `docs/` explains design choices.

## Gotchas

- Port 5432 may belong to a local Postgres that rejects the `rag` user; use another port.
- `next build` rewrites `frontend/next-env.d.ts`; restore it with `git checkout`.
- New model: add its price to `PRICES`, check it accepts our parameters
  (`is_reasoning_model`), and rerun the evals. Check OpenAI's deprecations page now and then.
- Rate limiting trusts only `CLIENT_IP_HEADER` (`cf-connecting-ip`), never `X-Forwarded-For`.
- The backend screens chat history too, so the UI must not resend blocked messages.
