# How to run

## 1. Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node 20.19+ or 22.12+ (required by Vite)
- An OpenAI API key and a Tavily API key

## 2. Set up keys

Create a `.env` file in the project root:

```
OPEN_API_KEY=sk-...
TAVILY_KEY=tvly-...
```

(The name is `OPEN_API_KEY`, not `OPENAI_API_KEY`.)

## 3. Install

```
uv sync
cd frontend && npm install && cd ..
```

## 4. Start the app

Simplest: one server that serves the built frontend.

```
cd frontend && npm run build && cd ..
uv run uvicorn api.main:app --port 8000
```

Open http://localhost:8000.

For development with hot reload, use two terminals instead:

```
uv run uvicorn api.main:app --reload --port 8000      # terminal 1: backend
cd frontend && npm run dev                            # terminal 2: open http://localhost:5173
```

## 5. Run from the command line (no UI)

```
uv run -m agent.run --party 8 --diet halal --date 2026-12-25 --time 19:00
```

## 6. Tests

```
uv run pytest
```

See `README.md` for evals, the LLM judge and the project layout.
