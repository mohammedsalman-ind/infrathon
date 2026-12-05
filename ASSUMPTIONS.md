# Assumptions

- The demo uses `2026-12-05` unless `DEMO_TODAY` is set. Date offsets, generated fixture dates, and the oracle share that date. The last-30-days and next-14-days windows include their boundaries. More than 90 days ago excludes day 90.
- An assigned asset is still held. A returned asset is accounted for, and a lost asset is tracked separately. An unresolved ticket is either `open` or `in_progress`. An existing unresolved ticket of the same requester and category blocks another ticket.
- The six recent exits include the two alias and case examples. One active HR record supersedes its earlier exited record when both have the same normalized work email. IT records without a matching HR identity stay unverifiable.
- Both services run on loopback and expose operational endpoints for local testing. The generated MCP surface exposes business actions selected for the demo. The approved write creates a ticket and leaves the access grant unchanged.
- Synapse 0.1.9 and the official Python MCP SDK produce and serve the adapters. ExitGuard stores validated outputs outside the scanned service directories. Live-update failures restore the prior route and cache.
- Groq was authorized for this workspace. The local `.env` selects the working OpenAI-compatible model after a tool-calling connectivity check. Model and provider selection stay configurable. Serial tool callers can stage several proposals for one approval before ticket creation.
- Evaluation uses fresh synthetic data and the same agent loop as the UI. The full run leaves the access-grants route available and may leave synthetic tickets in the database. Reset restores the v1 demo state.

- The supplied system prompt is preserved verbatim. A supplemental runtime instruction reinforces result scope, alias disclosure, active-record checks and post-departure usage. Displayed identifiers and ISO dates normalize typographic dashes before grounding. Completion output is capped to keep tool-calling requests within provider quotas.

- Historical exit reads trigger an additional MCP HR inventory read when the current employment context is incomplete. That read provides a compact identity reference for rehire and alias checks, while the trace retains its complete source response. The configured evaluation pause is 30 seconds for the current Groq quota.

- Final model responses use an internal report formatter with explicit match flags and source tags. It renders matching findings and capability limitations. This formatter performs no HTTP or MCP operation. The live inventory and trace counters contain the Synapse-generated business tools.

- Groq 120B reached its daily token allowance during verification. The configured model was switched to the available `openai/gpt-oss-20b`, with a 15-second evaluation pause. Provider-rejected malformed tool invocations are retried against the published schemas.

- Batch ticket proposals can be included in the internal read-only `get_audit_report` formatter so serial tool-calling models submit one approval plan. Every proposed mutation still passes the actual MCP write policy, validation, duplicate checks, approval and audit path. Duplicate checks include primary emails and observed HR aliases. The current full evaluation uses a 45-second inter-question pause for the provider quota.

- Runtime verification covered Windows. A clean exported source checkout passed the full bootstrap and official MCP smoke calls. macOS and Linux use cross-platform paths and standard Uvicorn process handling, with runtime execution on those platforms still pending.
