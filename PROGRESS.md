# Progress

- [x] Phase 1. Build and verify the two legacy services.
- [x] Phase 2. Generate and smoke-test the Synapse MCP servers.
- [x] Phase 3. Build and verify the agent and write controls.
- [x] Phase 4. Build and verify the demo UI.
- [ ] Phase 5. Pass the complete oracle-backed real-model evaluation.
- [x] Phase 6. Verify live-update apply, revert, and apply.
- [x] Phase 7. Finish docs and verify the demo bootstrap from a clean checkout on Windows.

The current offline suite passes 57 tests. Repairs cover strict read arguments, compact cohort identity checks, optional native final answers, bounded empty/greeting/scope recovery, model fallback, configurable reasoning/output budgets, and merging staged plus formatter ticket proposals before one approval. Both generated v1 MCP adapters passed official-SDK stdio reads after the final reset.

RESULTS.md is the latest completed full real-model run: 8/15 (53.3%), before 8/12, after 0/3, zero ungrounded identifiers. It predates the later lean-read and batch-merge repairs. Provider daily exhaustion switched that run from GPT-OSS 20B to Qwen; repeated 429s, malformed calls and one aggregate-scope error prevented acceptance. The live update took 8.73 seconds and the next question discovered and called the new READ tool.

Later focused checks passed Q10 on Qwen (15.9 s), Q7 on GPT-OSS 120B (13.8 s), and Q13 on GPT-OSS 120B (6.7 s), each with zero ungrounded IDs. Q15 produced an incomplete plan and exhausted the remaining GPT allowances. Its staged-plus-formatter merge defect is now repaired and covered by two regressions, but still needs real-model verification. Focused results are retained under ignored logs; they do not replace the full report.

The user requested continued use of the existing Groq quota without an upgrade. All three available chat models subsequently returned explicit 200,000-token/day exhaustion errors. Qwen also enforces separate 7,000 input-token/minute and 1,000 output-token/minute limits; aggregate response headers alone do not describe these. Qwen output-cap experiments did not establish acceptance. Current ignored configuration selects GPT-OSS 120B, GPT-OSS 20B as a daily-quota fallback, low reasoning, a 2,048-token output cap, provider validation enabled, and 45-second evaluation pauses. No credentials are printed or committed. The remaining full verification needs sufficient quota refill.

The demo is freshly seeded in v1. No evaluation process remains active. Previous apply/revert cycles retained the agent instance; applies measured 4.58 s and 3.50 s, reverts 2.95 s and 2.88 s. Desktop/mobile UI, safe Markdown, trace, grounding and approval interactions were verified in isolated headless Chrome. A clean exported Windows checkout passed setup, seed, services, fresh Synapse discovery, stdio smoke calls and agent health/status checks. macOS/Linux runtime execution remains unverified.
