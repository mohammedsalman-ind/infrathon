# ExitGuard

HR knows who left and when. IT knows who still has a laptop, an open support ticket, or an active account. ExitGuard joins those records so an offboarding reviewer can see which people still need attention and why. Everything in the demo is synthetic and uses `acme.example` email addresses.

```mermaid
flowchart LR
    Browser[Reviewer browser] -->|Questions and approvals| Agent[ExitGuard agent on port 8000]
    Agent -->|Answers and live trace over SSE| Browser
    Agent <-->|Tool calls and responses| Model[OpenAI-compatible model]
    Agent <-->|stdio per question| HRMCP[Generated HR MCP server]
    Agent <-->|stdio per question| ITMCP[Generated IT MCP server]
    HRMCP <-->|HTTP| HR[HRMS on port 8001]
    ITMCP <-->|HTTP| IT[IT Desk on port 8002]
    HR --> HRDB[(HR SQLite)]
    IT --> ITDB[(IT SQLite)]
    Synapse[Synapse Auto build] -.->|Generates| HRMCP
    Synapse -.->|Generates| ITMCP
```

## Five-command quickstart

Install Python 3.11+, Node.js 20+, and the Synapse CLI. Run all commands from the repository root. [Synapse build notes](SYNAPSE_NOTES.md)

```text
npm install -g @2ndbrainlabs-ai/synapse-cli
```

If PowerShell blocks the `npm.ps1` launcher, run the same install with `npm.cmd`.

**Terminal 1**

```text
python exitguard.py setup
python exitguard.py seed
python exitguard.py services
```

`setup` creates `.venv` and copies `.env.example` to `.env` when needed. Set `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in `.env` for a tool-calling OpenAI-compatible model. To use the same Groq credential for Synapse's local build, set `LLM_BASE_URL=https://api.groq.com/openai/v1` and `SYNAPSE_PROVIDER=groq`. Synapse 0.1.9 checks provider credentials before it starts Auto generation. Keep credentials in the ignored `.env` file. The default `DEMO_TODAY` is `2026-12-05`. [.env.example](.env.example) · [Groq OpenAI compatibility](https://console.groq.com/docs/openai)

Leave both legacy services running in terminal 1. Once they have started, open terminal 2.

**Terminal 2**

```text
python exitguard.py build-mcp
python exitguard.py agent
```

Open the chat and ask **Who left in the last 30 days and still holds a laptop?** [ExitGuard at 127.0.0.1:8000](http://127.0.0.1:8000)

Add `--smoke` to `build-mcp` to list the generated tools and call each backend over stdio. Use `python exitguard.py doctor` to check local prerequisites, configuration, seed files, generated servers, and port availability.

For Claude Desktop, replace the Python and server paths in the example configuration with absolute paths. On Windows, the Python executable is `.venv\Scripts\python.exe`. For VS Code, place the same entries under `servers` in `.vscode/mcp.json` and add `"type": "stdio"` to each server. [MCP client example](mcp/mcp_client_config.example.json)

## How the parts fit together

- **Synapse generates** two Python MCP servers from explicit allowlists of FastAPI routes. The build workflow validates the output and applies repeatable schema and request fixes in `scripts/postbuild_fix.py` before storing the servers under `mcp/generated/`. [Endpoint inventory](ENDPOINTS.md) · [Synapse build notes](SYNAPSE_NOTES.md)
- **ExitGuard supplies** the two HTTP services, the deterministic seed, the MCP client and model loop, the browser UI, and the SQLite-backed evaluator. The legacy services handle HTTP and SQLite. The agent starts fresh MCP sessions for each question.
- **The live update** inserts `GET /access-grants` in IT Desk, waits for Uvicorn to reload the API, and runs Synapse discovery again. The next question discovers the new tool while the agent keeps running. [Demo script](DEMO_SCRIPT.md)

## Write approval and evidence

- The agent uses HTTP method evidence to classify tools and defaults uncertain tools to write approval. It checks for explicit write intent, validates the ticket category, and requires the requester email to appear in that question's tool results.
- Proposed writes appear together in one human approval card. The agent checks for existing unresolved tickets for the same requester and category, then rechecks approved items before creating them. Decisions and outcomes go to `logs/audit.jsonl`.
- The trace shows the source, arguments, duration, and result preview for each call. The final report uses explicit match flags to keep rows within the requested cohort. The grounding check flags employee IDs, asset tags, ticket IDs, and email addresses that lack supporting tool results. Events go to `logs/agent.jsonl`.

## Evaluation and live demo

With the services and generated MCP servers available, run `python exitguard.py eval --full` to evaluate the same agent loop against the two seeded SQLite databases. The run reseeds the databases, evaluates v1, applies the update, evaluates v2, and exercises approval and duplicate prevention. It writes observed results to `RESULTS.md`. Run `python exitguard.py reset` before recording the v1 demo. [Submission checklist](SUBMISSION_CHECKLIST.md)

Use `python exitguard.py live-update apply` to add the access-grants route and `python exitguard.py live-update revert` to restore the v1 tool list. Leave the agent running when applying or reverting the update.

Run the offline tests with `.venv\Scripts\python.exe -m pytest` on Windows or `.venv/bin/python -m pytest` on macOS and Linux.

## Limitations

The demo runs on loopback with synthetic records and a single local reviewer. It covers pull-based audits and ticket creation. Access revocation itself happens outside the app. Each question has a 10-iteration, 90-second budget, and large tool results can be truncated. Grounding checks identifier presence. The evaluator separately checks whether the agent interpreted dates, statuses, and identity matches correctly.
