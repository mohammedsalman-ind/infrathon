# Progress

- [x] Phase 1. Build and verify the two legacy services.
- [x] Phase 2. Generate and smoke-test the Synapse MCP servers.
- [x] Phase 3. Build and verify the agent and write controls.
- [x] Phase 4. Build and verify the demo UI.
- [ ] Phase 5. Run the oracle-backed evaluation and generate results.
- [x] Phase 6. Verify live-update apply, revert, and apply.
- [x] Phase 7. Finish docs and verify the demo bootstrap from a clean checkout on Windows.

Verified 36 offline tests. Real-model acceptance is blocked by the current inference quota. Both GPT-OSS models reached their 200,000-token daily allowance. Qwen is limited to 7,000 tokens/minute and the observed questions exceeded the 90-second deadline. A higher-quota endpoint or allowance refill is needed for the remaining full verification. Live-update applies measured 4.58 s and 3.50 s, with reverts at 2.95 s and 2.88 s. UI JavaScript syntax and HTTP/SSE contract checks pass. An isolated headless Chrome check verified desktop/mobile screenshots, safe Markdown, trace, grounding, selection approval, duplicate exclusion and rejection after interactive automation failed.

The latest completed full evaluation is RESULTS.md, with 10/15 passes (66.7%) and one ungrounded identifier before the subsequent grounding repair. Later changes passed 36 offline tests. A focused real write test approved exactly two expected tickets, created none on retry, and hit a provider rate limit before its retry answer. These checks do not satisfy Phase 5 yet.

A clean exported checkout used a new virtualenv and successfully ran setup, seed, services, fresh Synapse discovery, both official stdio smoke reads, agent startup, health/status checks, and 34 tests. Two subsequent provider-budget unit tests bring the root suite to 36. Credentials stayed in the ignored root .env and process environment.
