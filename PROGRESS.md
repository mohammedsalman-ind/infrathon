# Progress

- [x] Phase 1. Build and verify the two legacy services.
- [x] Phase 2. Generate and smoke-test the Synapse MCP servers.
- [x] Phase 3. Build and verify the agent and write controls.
- [x] Phase 4. Build and verify the demo UI.
- [ ] Phase 5. Run the oracle-backed evaluation and generate results.
- [x] Phase 6. Verify live-update apply, revert, and apply.
- [ ] Phase 7. Finish docs and verify the demo workflow.

Verified 33 offline tests. Real full-model evaluation is running with Groq openai/gpt-oss-20b after the 120B daily allowance was exhausted. Live-update applies measured 4.58 s and 3.50 s, with reverts at 2.95 s and 2.88 s. UI JavaScript syntax and HTTP/SSE contract checks pass. An isolated headless Chrome check verified desktop/mobile screenshots, safe Markdown, trace, grounding, selection approval, duplicate exclusion and rejection after interactive automation failed.
